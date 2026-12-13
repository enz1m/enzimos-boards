# TPM compatibility experiment

Apply `tpm-hmac-off.config` to a separate kernel package for qualification.
Disabling TPM2 HMAC reduces bus protection and can leave context-dependent TPM
operations unavailable. Keep passphrase unlock available. The release builder
uses its verified ISO kernel and does not apply this fragment.

A board kernel would require signed packages and matching modules, initramfs
and boot-slot publication in each update. Prefer an upstream fix scoped to
identified firmware when it can preserve TPM integrity protections.
