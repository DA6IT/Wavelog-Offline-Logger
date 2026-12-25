# Third-party notices

## Hamlib

The Windows build of DA6IT.de Wavelog Offline Logger contains unmodified
Windows x64 binaries from the Hamlib project, currently Hamlib 4.7.2. The
macOS and Linux builds contain `rigctld` and `rotctld` compiled from the corresponding
official source archive for the target architecture.

On Windows, the user may explicitly install a newer stable official Hamlib
x64 release from CAT Setup. The application verifies the GitHub release asset
SHA-256 digest before activation and retains the license and notice files from
that archive alongside the updated runtime.

- Project: https://github.com/Hamlib/Hamlib
- Release: https://github.com/Hamlib/Hamlib/releases/tag/4.7.2
- Source archive and corresponding source code are available from that release.

Hamlib's library and program components are distributed under the LGPL/GPL
terms supplied by the Hamlib project. The original `LICENSE.txt`, `COPYING.txt`,
`COPYING.LIB.txt`, author information and readme files are embedded unchanged
with the Hamlib binaries in the application's `hamlib` folder. The reproducible
macOS/Linux build commands and the pinned source archive checksum are provided
in `scripts/prepare-hamlib-macos.sh` and `scripts/prepare-hamlib-linux.sh`.

The main DA6IT.de Wavelog Offline Logger source remains licensed under the MIT
License. Hamlib runs as separate `rigctld` and `rotctld` processes and is accessed through
their documented local TCP protocols.

## Python

The Windows version installs the official CPython 3.12.10 runtime distributed
by the Python Software Foundation into the application's private runtime
directory. The download URL and SHA-256 checksum are pinned in the Windows
bootstrapper. macOS and Linux packages are likewise built with CPython.

- Project: https://www.python.org/
- License: https://docs.python.org/3/license.html
- License name: Python Software Foundation License

## Pillow

Release packages include Pillow 13.0.0 for displaying QRZ station photos.
Pillow is distributed under the MIT-CMU license.

- Project: https://github.com/python-pillow/Pillow
- License: https://github.com/python-pillow/Pillow/blob/main/LICENSE

## Natural Earth

The world map on the statistics page uses simplified land outlines from
Natural Earth 1:110m (`ne_110m_land`), embedded in `feature_stats_mapdata.py`.
Natural Earth data is in the public domain; no attribution is required, it is
credited here as a courtesy.

- Project: https://www.naturalearthdata.com/
- Terms of use: https://www.naturalearthdata.com/about/terms-of-use/

## HamQSL solar data (N0NBH)

The space weather display ("Funkwetter") shows solar and band-condition data
from the public feed `https://www.hamqsl.com/solarxml.php`, provided by Paul
Herrman, N0NBH (hamqsl.com). The data is fetched at runtime and not bundled.
HamQSL permits its use as long as the credit to N0NBH and to the original data
providers is kept intact: solar data and conditions from NOAA SWPC, solar flux
from Space Weather Canada, MUF data from the Lowell GIRO Data Center (LGDC).
The application shows "Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada,
LGDC)" / "Data: …" in the display's tooltip.

- Source and terms: https://www.hamqsl.com/solar.html

## Truststore

Release packages include truststore 0.10.4 so HTTPS certificate validation can
use the native trust stores and certificate services of Windows, macOS and Linux.
Truststore is distributed under the MIT license.

- Project: https://github.com/sethmlarson/truststore
- License: https://github.com/sethmlarson/truststore/blob/main/LICENSE

## Certifi

Release packages include certifi 2026.10.19 as a verified CA-bundle fallback for
portable Python runtimes. Certifi is distributed under the Mozilla Public
License 2.0.

- Project: https://github.com/certifi/python-certifi
- License: https://github.com/certifi/python-certifi/blob/master/LICENSE
