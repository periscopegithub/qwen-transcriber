"""Accept a Hugging Face token privately in a local console, never in chat."""
import getpass
import os
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = "https://huggingface.co/pyannote/speaker-diarization-community-1"

def main():
    print("1. Sign into Hugging Face and accept the model's access conditions:")
    print(MODEL)
    print("2. Create a READ token with access to the approved gated model:")
    print("https://huggingface.co/settings/tokens")
    print("3. Paste the token below. It will be hidden and stored only in this setup folder.")
    token = getpass.getpass("Hugging Face token (hidden): ").strip()
    if not token:
        raise SystemExit("No token entered; nothing changed.")
    headers = {"Authorization": "Bearer " + token}
    for url, label in [
        ("https://huggingface.co/api/whoami-v2", "login"),
        (MODEL + "/resolve/main/config.yaml", "Community-1 access"),
    ]:
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                response.read()
        except urllib.error.HTTPError:
            if label == "login":
                raise SystemExit("Login rejected. Create a valid read token and try again.") from None
            raise SystemExit("Model access rejected. Accept the model conditions and allow gated-model access on the token, then try again.") from None
        except (OSError, TimeoutError):
            raise SystemExit("Could not reach Hugging Face. Check your connection and try again.") from None
        print(label + ": OK")
    token_path = ROOT / "runtime" / "huggingface" / "token"
    token_path.parent.mkdir(parents=True, exist_ok=True)
    # Restrict the token file on multi-user POSIX hosts from its creation.
    with os.fdopen(os.open(token_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600),
                   "w", encoding="utf-8") as handle:
        handle.write(token)
    if os.name == 'posix':
        token_path.chmod(0o600)
    print("Login saved. Run Download-Models or use Models in Qwen Transcriber.")

if __name__ == "__main__":
    main()
