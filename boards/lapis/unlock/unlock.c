// SPDX-License-Identifier: MIT
#include <endian.h>
#include <fcntl.h>
#include <libcryptsetup.h>
#include <openssl/crypto.h>
#include <openssl/sha.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/random.h>
#include <sys/resource.h>

#define INDEX 0x01854400
#define SLOT 31
#define TYPE "enzimos-lapis-nv"
#define OWNER 0x40000001
// AUTHWRITE, WRITEALL, WRITEDEFINE, AUTHREAD, NO_DA and READ_STCLEAR.
#define ATTR ((1u<<2)|(1u<<12)|(1u<<13)|(1u<<18)|(1u<<25)|(1u<<31))
#define COMPLETE (ATTR|(1u<<11)|(1u<<29))
#define LOCKED (1u<<28)
#define MAPPER "enzimos-crypt"

enum command_code {
    NV_READ_PUBLIC = 0x169,
    PCR_READ = 0x17e,
    NV_READ = 0x14e,
    NV_READ_LOCK = 0x14f,
    NV_DEFINE = 0x12a,
    NV_WRITE = 0x137,
    NV_WRITE_LOCK = 0x138,
    NV_UNDEFINE = 0x122,
};

static unsigned char auth[32], reply[4096];
static int tpm = -1;
static const int absent = -2;

static void put32(void *p, uint32_t v) {
    v = htobe32(v);
    memcpy(p, &v, 4);
}

static uint32_t get32(const void *p) {
    uint32_t v;
    memcpy(&v, p, 4);
    return be32toh(v);
}

// NV password authorization identifies the volume. Its UUID is public.
static int command(unsigned code, unsigned first, unsigned second,
                   const void *data, size_t len) {
    unsigned char buf[256] = {0x80, 1};
    size_t n = 10;
    put32(buf + 6, code);
    if (first) {
        put32(buf + n, first);
        n += 4;
    }
    if (second) {
        put32(buf + n, second);
        n += 4;
    }
    if (code != NV_READ_PUBLIC && code != PCR_READ) {
        size_t size = first == INDEX ? 32 : 0;
        buf[1] = 2;
        put32(buf + n, 9 + size);
        put32(buf + n + 4, 0x40000009);
        buf[n + 12] = size;
        memcpy(buf + n + 13, auth, size);
        n += 13 + size;
    }
    if (len > sizeof(buf) - n) return -1;
    if (len) memcpy(buf + n, data, len);
    n += len;
    put32(buf + 2, n);
    ssize_t sent = write(tpm, buf, n);
    OPENSSL_cleanse(buf, sizeof(buf));
    if (sent != (ssize_t)n) return -1;
    ssize_t count = read(tpm, reply, sizeof(reply));
    if (count < 10 || get32(reply + 2) != (unsigned)count) return -1;
    unsigned rc = get32(reply + 6);
    if (rc) {
        if (code == NV_READ_PUBLIC && rc == 0x18b) return absent;
        fprintf(stderr, "NV unlock command %x returned %x\n", code, rc);
        return -1;
    }
    return count;
}

static bool public_matches(uint32_t attrs) {
    return get32(reply + 2) == 62 &&
        get32(reply + 12) == INDEX && get32(reply + 18) == attrs &&
        !memcmp(reply + 16, "\0\x0b", 2) && get32(reply + 22) == 32;
}

static bool derive(unsigned char key[32]) {
    unsigned char material[96];
    if (command(NV_READ_PUBLIC, INDEX, 0, NULL, 0) != 62 || !public_matches(COMPLETE) ||
        command(NV_READ, INDEX, INDEX, "\0\x20\0\0", 4) != 53 ||
        get32(reply + 10) != 34 || reply[14] || reply[15] != 32) return false;
    memcpy(material, reply + 16, 32);
    OPENSSL_cleanse(reply, sizeof(reply));
    // Lock even if a changed firmware state will make the disk key unusable.
    const unsigned char selection[] = {0,0,0,1, 0,11,3,3,0,0};
    bool ok = command(NV_READ_LOCK, INDEX, INDEX, NULL, 0) >= 0 &&
        command(NV_READ_PUBLIC, INDEX, 0, NULL, 0) == 62 && public_matches(COMPLETE | LOCKED) &&
        command(PCR_READ, 0, 0, selection, sizeof(selection)) == 96 &&
        !memcmp(reply + 14, selection, sizeof(selection)) &&
        get32(reply + 24) == 2 && reply[28] == 0 && reply[29] == 32 &&
        reply[62] == 0 && reply[63] == 32;
    if (ok) {
        memcpy(material + 32, reply + 30, 32);
        memcpy(material + 64, reply + 64, 32);
        ok = SHA256(material, sizeof(material), key) != NULL;
    }
    OPENSSL_cleanse(material, sizeof(material));
    return ok;
}

static bool enrolled(struct crypt_device *cd) {
    const char *type = NULL;
    return crypt_token_status(cd, SLOT, &type) > CRYPT_TOKEN_INACTIVE &&
        type && !strcmp(type, TYPE) && crypt_token_is_assigned(cd, SLOT, SLOT) == 0;
}

static int unlock(struct crypt_device *cd) {
    unsigned char key[32] = {0};
    if (!enrolled(cd)) return 0;
    for (int i = 0; i < 50 && tpm < 0; i++) {
        tpm = open("/dev/tpmrm0", O_RDWR | O_CLOEXEC);
        if (tpm < 0) usleep(100000);
    }
    bool ok = tpm >= 0 && derive(key) &&
        crypt_activate_by_passphrase(cd, MAPPER, SLOT, (char *)key, 32, 0) == SLOT;
    OPENSSL_cleanse(key, sizeof(key));
    if (!ok) return 1;
    int fd = open("/run/enzimos-lapis-unlocked", O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC, 0600);
    if (fd >= 0) close(fd);
    return 0;
}

static bool provision(unsigned char key[32]) {
    unsigned char parameters[50] = {0, 32};
    memcpy(parameters + 2, auth, 32);
    parameters[35] = 14;
    put32(parameters + 36, INDEX);
    parameters[41] = 11;
    put32(parameters + 42, ATTR);
    parameters[49] = 32;
    unsigned char data[36] = {0, 32};
    if (getrandom(data + 2, 32, 0) != 32 ||
        command(NV_DEFINE, OWNER, 0, parameters, sizeof(parameters)) < 0) return false;
    bool ok = command(NV_WRITE, INDEX, INDEX, data, sizeof(data)) >= 0 &&
        command(NV_WRITE_LOCK, INDEX, INDEX, NULL, 0) >= 0 && derive(key);
    OPENSSL_cleanse(data, sizeof(data));
    if (!ok) command(NV_UNDEFINE, OWNER, INDEX, NULL, 0);
    return ok;
}

static int change(struct crypt_device *cd, bool enable) {
    char password[1001];
    size_t n = fread(password, 1, sizeof(password), stdin);
    if (!n || n == sizeof(password) || ferror(stdin) ||
        crypt_activate_by_passphrase(cd, NULL, 0, password, n, 0) != 0) return 2;
    tpm = open("/dev/tpmrm0", O_RDWR | O_CLOEXEC);
    if (tpm < 0) return 1;
    if (enrolled(cd)) {
        int size = command(NV_READ_PUBLIC, INDEX, 0, NULL, 0);
        if (size != absent) {
            // Authenticate against this disk before using owner authority to remove the index.
            if (size != 62 || (!public_matches(COMPLETE | LOCKED) && !public_matches(COMPLETE)) ||
                command(NV_READ_LOCK, INDEX, INDEX, NULL, 0) < 0 ||
                command(NV_UNDEFINE, OWNER, INDEX, NULL, 0) < 0) return 1;
        }
        if (crypt_keyslot_destroy(cd, SLOT) < 0 ||
            crypt_token_json_set(cd, SLOT, NULL) < 0) return 1;
    }
    if (!enable) return 0;
    if (crypt_keyslot_status(cd, SLOT) != CRYPT_SLOT_INACTIVE ||
        crypt_token_status(cd, SLOT, NULL) != CRYPT_TOKEN_INACTIVE) return 1;
    // A uniformly random disk key needs no passphrase stretching during startup.
    const struct crypt_pbkdf_type kdf = {
        .type = CRYPT_KDF_PBKDF2, .hash = "sha256", .iterations = 100000,
        .flags = CRYPT_PBKDF_NO_BENCHMARK,
    };
    if (crypt_set_pbkdf_type(cd, &kdf) < 0) return 1;
    unsigned char key[32];
    if (!provision(key)) return 1;
    bool added = crypt_keyslot_add_by_passphrase(cd, SLOT, password, n, (char *)key, 32) == SLOT;
    OPENSSL_cleanse(password, sizeof(password));
    const char *token = "{\"type\":\"" TYPE "\",\"keyslots\":[\"31\"]}";
    bool ok = added && crypt_activate_by_passphrase(cd, NULL, SLOT, (char *)key, 32, 0) == SLOT &&
        crypt_token_json_set(cd, SLOT, token) == SLOT;
    OPENSSL_cleanse(key, sizeof(key));
    if (!ok) {
        if (added) crypt_keyslot_destroy(cd, SLOT);
        command(NV_UNDEFINE, OWNER, INDEX, NULL, 0);
    }
    return ok ? 0 : 1;
}

int main(int argc, char **argv) {
    struct rlimit disabled = {0, 0};
    if (setrlimit(RLIMIT_CORE, &disabled)) return 1;
    struct crypt_device *cd = NULL;
    if ((argc != 2 && argc != 3) || crypt_init(&cd, argv[1]) || crypt_load(cd, CRYPT_LUKS2, NULL)) return 1;
    const char *uuid = crypt_get_uuid(cd);
    if (!uuid || !SHA256((const unsigned char *)uuid, strlen(uuid), auth)) return 1;
    int result = 1;
    if (argc == 2) result = unlock(cd);
    else if (!strcmp(argv[2], "tpm")) result = change(cd, true);
    else if (!strcmp(argv[2], "passphrase")) result = change(cd, false);
    crypt_free(cd);
    return result;
}
