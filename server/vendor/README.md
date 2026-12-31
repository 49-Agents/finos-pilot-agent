# Code of others, unchanged

`pypdf/` is pypdf 7.4.2, which reads the text of PDFs. It is the `pypdf/` folder of the wheel
`pypdf-7.4.2-py3-none-any.whl` from PyPI (https://pypi.org/project/pypdf/7.4.2/), sha256
`50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7`, and nothing in it was changed.
Its licence is BSD-3-Clause: `pypdf-7.4.2.dist-info/licenses/LICENSE`, with the wheel's `METADATA`
beside it.

The server uses it when the image has no `pypdf` of its own (`pdf_reader` in `server/data/files.py`).
For another version, put the folder, `METADATA` and `LICENSE` of its wheel here, and its name and
checksum above.
