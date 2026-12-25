"""Install the local PDF font during setup only. No run-time network fallback."""

import hashlib
from pathlib import Path
import tempfile
import urllib.request

DIRECTORY = Path(__file__).resolve().parent / 'runtime' / 'fonts'
FONT = DIRECTORY / 'NotoSansHK.ttf'
BASE = (
    'https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/notosanshk/'
)
FILES = {
    'OFL.txt': ('OFL.txt', '1c05c68c34f9708415aada51f17e1b0092d2cea709bf4a94cd38114f9e73d7d9'),
    FONT.name: (
        'NotoSansHK%5Bwght%5D.ttf',
        '76098ee78ec234cd4f8c950742b3f766fea2f8b43d5180d901048f4fc86c6849',
    ),
}


def install():
    DIRECTORY.mkdir(exist_ok=True, parents=True)
    for name, (slug, checksum) in FILES.items():
        path = DIRECTORY / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
            continue
        with urllib.request.urlopen(BASE + slug, timeout=120) as response:
            data = response.read(32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != checksum:
            raise RuntimeError('Unexpected font revision. Check the Noto Sans HK download before updating.')
        with tempfile.TemporaryDirectory(dir=DIRECTORY) as tmp:
            source = Path(tmp) / name
            source.write_bytes(data)
            source.replace(path)


if __name__ == '__main__':
    install()
    print('Local PDF font is ready.')
