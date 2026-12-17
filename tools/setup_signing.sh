#!/bin/bash
# Один раз: створює постійний сертифікат підпису і кладе його в секрети GitHub.
# Після цього кожна збірка підписується однаково, і macOS зберігає дозвіл «Запис екрана» між оновленнями.
set -e
cd "$(dirname "$0")/.."
command -v gh >/dev/null || { echo "Потрібен gh (brew install gh)"; exit 1; }
OPENSSL=/usr/bin/openssl
[ -x "$OPENSSL" ] || OPENSSL=$(command -v openssl)

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
PW=$("$OPENSSL" rand -hex 16)

cat > "$T/cs.cnf" <<'EOF'
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = Preparaty Code Signing
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
subjectKeyIdentifier = hash
EOF

"$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 7300 -sha256 \
  -keyout "$T/cs.key" -out "$T/cs.crt" -config "$T/cs.cnf"

# Формат PKCS#12, який читає macOS (3DES/SHA1); OpenSSL 3 потребує -legacy.
if "$OPENSSL" version | grep -q "^OpenSSL 3"; then LEGACY="-legacy"; else LEGACY=""; fi
"$OPENSSL" pkcs12 -export $LEGACY -inkey "$T/cs.key" -in "$T/cs.crt" \
  -name "Preparaty Code Signing" -out "$T/cs.p12" -passout "pass:$PW"

base64 < "$T/cs.p12" | tr -d '\n' | gh secret set MACOS_CERT_P12
printf '%s' "$PW" | gh secret set MACOS_CERT_PASSWORD

# Резервна копія сертифіката (якщо колись знадобиться перенести репозиторій).
mkdir -p "$HOME/.preparaty-signing"
cp "$T/cs.p12" "$HOME/.preparaty-signing/cs.p12"
printf '%s\n' "$PW" > "$HOME/.preparaty-signing/password.txt"
chmod -R go-rwx "$HOME/.preparaty-signing"

echo "Готово: сертифікат створено і додано в секрети GitHub (MACOS_CERT_P12, MACOS_CERT_PASSWORD)."
echo "Резервна копія: ~/.preparaty-signing"
