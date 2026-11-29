# Third-party software

## sockseek

The desktop app includes an unmodified copy of **sockseek** (formerly sldl /
slsk-batchdl) by fiso64. The app runs it as a separate program to search and
download from Soulseek.

- Version: see `packaging/sockseek.json` (also shown under Help > About and licenses)
- Home page: https://github.com/fiso64/sockseek
- License: GNU Affero General Public License v3.0. The full text ships with the
  app at `vendor/sockseek/LICENSE`.
- Source code: the exact source for the bundled version is at the `source`
  link in `packaging/sockseek.json`. It is also attached to each FLAC Soul
  Brother release as `sockseek-<version>-source.tar.gz`.

## mutagen

Used to read audio tags. Licensed under the GNU GPL v2 or later.
https://github.com/quodlibet/mutagen

## Python and Tk

The packaged app includes the Python runtime (PSF License) and Tcl/Tk
(BSD-style license).
