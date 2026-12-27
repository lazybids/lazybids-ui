# LazyBIDS-UI Documentation

LazyBIDS-UI is a web-based interface for managing and interacting with BIDS (Brain Imaging Data Structure) datasets. It provides a user-friendly way to explore, analyze, and share neuroimaging data while leveraging the power of the LazyBIDS library.

## Table of Contents

1. [Introduction](#introduction)
2. [Getting Started](#getting-started)
3. [User Interface](#user-interface)
4. [Features](#features)
5. [LazyBIDS Library](#lazybids-library)
6. [REST API](#rest-api)
7. [Contributing](#contributing)

## Introduction

LazyBIDS-UI is designed to simplify the process of working with BIDS datasets. It provides a web interface that allows users to:

- Browse and explore BIDS datasets in a graphical user interface
- View and analyze neuroimaging data
- Manage datasets, subjects, sessions, and scans
- Interact with BIDS datasets using REST-API or [LazyBIDS](https://lazybids.github.io/lazybids) python library

## Getting Started

## Development setup

Use Python 3.12, Poetry 2.5 and Node 24. Check out the matching feature branches
side by side as `lazybids/` and `lazybids-ui/`. From the UI repository run

```bash
npm ci
poetry install
poetry run lazybids-ui
```

Open http://127.0.0.1:8000. Use only trusted local data. The server has no
authentication. The catalogue defaults to database.db in the working directory.
Set LAZYBIDS_DATABASE_URL, LAZYBIDS_DATA_PATH and DATASET_CACHE_SIZE to override
the database, import folder and number of cached studies.

To try the examples, run `poetry run python ../lazybids/examples/synthetic.py`
from the UI repository before the single and longitudinal folders exist. Register either resulting folder via **Create new**.
Removing an entry from the catalogue preserves all files, including managed copies.
ZIP imports require dataset_description.json at the root. By default the extracted
files may occupy up to 95% of the free space in the import directory at the start
of extraction. Set LAZYBIDS_MAX_ZIP_GIB to a positive integer to impose an additional
uncompressed size limit in GiB. Zero (the default) disables that extra limit.
Allow temporary storage for the uploaded archive as well. A reverse proxy may
apply its own request size and timeout limits.

## Tests and builds

```bash
npx playwright install --with-deps chromium --only-shell
poetry run python -m pytest --cov=lazybids_ui
poetry build
```

Run `npm ci` before building to populate the vendored scripts and styles.
Use `-m "not browser"` for Python-only tests. The full suite uses temporary
SQLite databases, a loopback Uvicorn server and Chromium. OpenNeuro is mocked.
The paired CI workflow needs the corresponding core commit on GitHub.
For a local container, use BuildKit from the parent directory with
`docker build -f lazybids-ui/Dockerfile -t lazybids-ui .` and
`docker run --rm -p 127.0.0.1:8000:8000 lazybids-ui`.
The example container is ephemeral. Mount /data to persist the catalogue.

## User Interface
<iframe width="560" height="315" src="https://www.youtube.com/embed/VM2L-RWl9eI" title="LazyBIDS-UI Demo" frameborder="0" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe>


## Features

- Dataset Management
- Subject and Session Overview
- Scan Visualization
- Metadata Exploration
- Search Functionality
- Data Export

### Dataset Managment
LazyBIDS-UI provides multiple ways to add datasets to the system:

**Upload ZIP File**  
- Upload a compressed BIDS dataset directly through the web interface  
- Supports ZIP files containing complete BIDS-compliant datasets  
- Checks for the root description file and extracts the archive

**Local Directory**  
- Point to an existing BIDS dataset directory on the server  
- Useful for large datasets already present on the system  
- Supports both absolute and relative paths  
- No data copying required - works directly with the source files  

**OpenNeuro Integration**  
- Download datasets directly from OpenNeuro.org  
- Simply provide the OpenNeuro dataset ID (e.g., ds000001)  
- Automatically downloads and imports the complete dataset  
- Maintains all original metadata and file organization  

After import, datasets are immediately available for browsing, visualization, and analysis through the UI.


## LazyBIDS Library

LazyBIDS-UI is built on top of the LazyBIDS library, which provides powerful tools for working with BIDS datasets programmatically. For detailed information about the LazyBIDS library and its Python client to interact with datasets on the server, please visit:

[LazyBIDS Documentation](https://lazybids.github.io/lazybids/)

## REST API

LazyBIDS-UI exposes a REST API that allows programmatic access to BIDS datasets. This API can be used to integrate LazyBIDS-UI with other tools and workflows.

For detailed API documentation, including endpoints, request/response formats, and examples in various programming languages, please refer to:

[LazyBIDS-UI API Reference](https://lazybids.github.io/lazybids-ui/scalar)


## Contributing

We welcome contributions to LazyBIDS-UI! If you'd like to report a bug, suggest a feature, or contribute code, please visit our GitHub repository:

[LazyBIDS-UI on GitHub](https://github.com/lazybids/lazybids-ui)
