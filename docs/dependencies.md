# Dependency decisions · 2.1.0rc1

The direct Python requirements come from PyPI. [pyproject.toml](../pyproject.toml) selects the environment, [setup](../tools/src/py/setup.py) adds the local pydcs checkout and a fixed pyproj. [Source metadata](../tools/upstream.json) records Git revisions and tree hashes. Package versions are direct pins. Transitive dependencies and platform wheels must be captured in the actual acceptance environment.

| Distribution | Pin | Installation and reason | License |
| --- | --- | --- | --- |
| PyYAML | 6.0.2 | Core, safe loading of technical configuration | MIT |
| packaging | 24.2 | Core, API version comparison | Apache-2.0 or BSD-2-Clause |
| jsonschema | 4.23.0 | Core, declarative package checks | MIT |
| lark | 1.2.2 | Core, literal Lua tables without executing a mission | MIT |
| pydcs | 1.0.0 at c6e16c8 | Author, replaces e20f328 for object readback and refreshed catalogs | LGPL-3.0-or-later |
| websockets | 15.0.1 | Codex extra and development socket fixture | BSD-3-Clause |
| pyproj | 3.8.0 | Author, projection dependency and catalog build | MIT |
| grpcio and grpcio-tools | 1.73.1 | Live or development, shared unary client and isolated descriptor generation | Apache-2.0 |
| protobuf | 6.31.1 | Live or development, generated message compatibility | BSD-3-Clause |
| setuptools | 80.9.0 | Live or development, keep the packaging interfaces used by this generator | MIT |

The isolated runtime can also bootstrap PySocks 1.7.1 for a configured SOCKS proxy. The live server's own installation is player-managed. Bindings may use the selected installation's proto files when available. Inspect the generated manifest and setup diagnostics for the actual source. Keep external compilers, Node, dcsctl, DMS and native accounts separate. Resolve each provider's license and dependencies from its package and source before installation. Do not redistribute third-party code or voice models based solely on this inventory.

## Local installer notes

For a prepared wheel directory, set `PIP_NO_INDEX=1` and `PIP_FIND_LINKS` to the directory. Setup skips network proxy bootstrapping in this mode. For pip 26.3.1 with SOCKS, the install subprocess uses pip’s bundled certificate store to avoid an incompatible proxy pool argument. Certificate verification stays enabled. An explicit PIP_USE_DEPRECATED setting takes precedence.
