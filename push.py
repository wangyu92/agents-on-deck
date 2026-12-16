"""Push notifications (Web Push: RFC 8030, 8188, 8291, 8292).

A device that turned notifications on is one subscription. The watcher in server.py calls notify() when a session needs
the user or finishes. The text is encrypted for the device, so the push service of the browser maker cannot read it.
Needs the cryptography package; without it the board runs without notifications."""
import base64, json, os, threading, time, urllib.error, urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# The server posts to an address the browser gives it, so only the known push services are accepted
HOSTS = ("push.apple.com", "fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com")
MAX_DEVICES = 20


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _raw(public_key):
    return public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hkdf(salt, secret, info, n):
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)


def encrypt(data, p256dh, auth, salt=None, key=None):
    """aes128gcm body for one device. salt and key are only given in tests."""
    salt, key = salt or os.urandom(16), key or ec.generate_private_key(ec.SECP256R1())
    device, mine = unb64(p256dh), _raw(key.public_key())
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device))
    ikm = _hkdf(unb64(auth), shared, b"WebPush: info\0" + device + mine, 32)
    cek, nonce = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16), _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(cek).encrypt(nonce, data + b"\2", None)


class Push:
    def __init__(self, folder, contact):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self.contact, self.file, self.lock = contact, os.path.join(folder, "devices.json"), threading.Lock()
        pem = os.path.join(folder, "vapid.pem")  # this server's identity; a new one would silence every device
        if not os.path.exists(pem):
            new = ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            self._write(pem, new)
        with open(pem, "rb") as fh:
            self.key = serialization.load_pem_private_key(fh.read(), None)
        self.public = b64(_raw(self.key.public_key()))
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.devices = json.load(fh)  # endpoint -> {"p256dh", "auth", "lang", "at"}
        except (OSError, ValueError):
            self.devices = {}

    @staticmethod
    def _write(path, data):
        with os.fdopen(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
            fh.write(data)
        os.replace(path + ".new", path)

    def _save(self):
        self._write(self.file, json.dumps(self.devices, indent=1).encode())

    def add(self, sub, lang):
        """Store a browser's subscription. Returns its endpoint, or None if it is not a valid one."""
        try:
            url, p, a = str(sub["endpoint"]), str(sub["keys"]["p256dh"]), str(sub["keys"]["auth"])
            u = urlsplit(url)
            host = u.hostname or ""
            ok = u.scheme == "https" and u.port in (None, 443) and len(url) < 2000 and any(host == h or host.endswith("." + h) for h in HOSTS)
            encrypt(b"", p, a)  # the keys must be usable
        except (KeyError, TypeError, ValueError):
            return None
        with self.lock:
            if not ok or (url not in self.devices and len(self.devices) >= MAX_DEVICES):
                return None
            self.devices[url] = {"p256dh": p, "auth": a, "lang": "ko" if lang == "ko" else "en", "at": int(time.time())}
            self._save()
        return url

    def remove(self, url):
        with self.lock:
            if self.devices.pop(url, None):
                self._save()

    def send(self, url, message):
        """Send one message (a dict) to one device. Returns the HTTP status, 0 if the service was not reached."""
        dev = self.devices.get(url)
        if not dev:
            return 404
        u = urlsplit(url)
        head = b64(b'{"typ":"JWT","alg":"ES256"}') + "." + b64(json.dumps(
            {"aud": "%s://%s" % (u.scheme, u.netloc), "exp": int(time.time()) + 12 * 3600, "sub": self.contact}).encode())
        r, s = decode_dss_signature(self.key.sign(head.encode(), ec.ECDSA(hashes.SHA256())))
        jwt = head + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        req = urllib.request.Request(url, encrypt(json.dumps(message, ensure_ascii=False).encode(), dev["p256dh"], dev["auth"]), {
            "Authorization": "vapid t=%s, k=%s" % (jwt, self.public), "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "high"})
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                return res.status
        except urllib.error.HTTPError as e:
            print("push: %s %d %s" % (u.hostname, e.code, e.read(200)), flush=True)
            if e.code in (404, 410):  # notifications were turned off, or the app was removed
                self.remove(url)
            return e.code
        except OSError as e:
            print("push:", u.hostname, repr(e)[:200], flush=True)
            return 0

    def notify(self, make):
        """Send make(lang) to every device."""
        for url, dev in list(self.devices.items()):
            self.send(url, make(dev["lang"]))
