# Releases
## Invalid configuration
A new checkout image with a malformed TAX_RATE may pass process readiness while requests fail with HTTP 500. Check conversion errors and compare the first failing timestamp with the configuration change.
## Version correlation
A nearby deployment alone does not establish cause. Match the changed key to a failing code path and a specific log event.
