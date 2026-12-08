# TLS certificate expiring

Alerts: `tls-certificate-expiry`
Last exercised: not exercised (needs staging) (Railway terminates TLS; the check is the owner's uptime service).

## Symptoms

- The outside uptime service's certificate check reports fewer than 14 days left for `https://<studio domain>`.
- Railway terminates TLS and issues and renews the certificate itself (Let's Encrypt). Studio has no certificate of
  its own and cannot check this from inside. A renewal fails when the domain's DNS no longer points at Railway
  (a changed record, an expired domain, a CAA record that forbids the issuer).

## Checks

```bash
echo | openssl s_client -connect <studio domain>:443 -servername <studio domain> 2>/dev/null | openssl x509 -noout -dates -issuer
dig +short CNAME <studio domain>
dig +short CAA <apex domain>
```

Railway dashboard → `web` → Settings → Networking → the custom domain: its status (a warning when the DNS record is
wrong) and the record it expects. The domain's registration expiry at the registrar.

## Fix

- DNS record wrong: set it back to the CNAME Railway shows; Railway retries issuance.
- CAA forbids Let's Encrypt: add `0 issue "letsencrypt.org"`.
- Domain expiring: renew it at the registrar.
- Still failing: remove and re-add the custom domain in Railway (a short outage on that hostname; do it in a quiet
  window).

## Verify

The `openssl` command shows a new `notAfter` about 90 days out; the uptime service's check is green.

## Escalate

Railway support when DNS is right and the certificate still does not renew; the owner for the registrar.
