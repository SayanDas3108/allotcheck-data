"""Signs adapters/adapters.json (registrar page selectors for the app) with Ed25519.

The private key never enters a repository: it is read from ALLOTCHECK_ADAPTER_KEY (a PEM file path), default
~/.allotcheck/adapters_ed25519_private.pem. `--new-key` creates it once and prints the public key, which is compiled
into the app (AdapterSpecs.PUBLIC_KEY) and kept in adapters/public_key.txt for the tests.

Output: adapters/adapters.json.sig (base64 signature over the exact bytes of adapters.json). store.py publishes both
to public/v1/. The app accepts a spec only with a valid signature, and specs never contain hosts or URLs: the PAN
allow-list stays compiled into the app.

Usage: python tools/sign_adapters.py [--new-key]
"""
import base64
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = os.environ.get("ALLOTCHECK_ADAPTER_KEY", os.path.join(os.path.expanduser("~"), ".allotcheck", "adapters_ed25519_private.pem"))


def public_b64(priv):
    der = priv.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode()


def main():
    if "--new-key" in sys.argv:
        if os.path.exists(KEY):
            sys.exit(f"{KEY} exists; not overwriting")
        os.makedirs(os.path.dirname(KEY), exist_ok=True)
        priv = Ed25519PrivateKey.generate()
        with open(KEY, "wb") as f:
            f.write(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(KEY, "rb") as f:
        priv = serialization.load_pem_private_key(f.read(), password=None)
    pub = public_b64(priv)
    with open(os.path.join(ROOT, "adapters", "public_key.txt"), "w", newline="\n") as f:
        f.write(pub + "\n")
    with open(os.path.join(ROOT, "adapters", "adapters.json"), "rb") as f:
        body = f.read()
    sig = base64.b64encode(priv.sign(body)).decode()
    with open(os.path.join(ROOT, "adapters", "adapters.json.sig"), "w", newline="\n") as f:
        f.write(sig + "\n")
    print("public key (X.509 DER, base64):", pub)
    print("signed", len(body), "bytes")


if __name__ == "__main__":
    main()
