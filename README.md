# LazyBIDS-UI | Pre-alpha release, expect bugs!

LazyBIDS-UI is a web-based user interface for interacting with BIDS datasets. It provides a visual and intuitive way to explore, manage, and analyze BIDS-compliant neuroimaging data, leveraging the power of [LazyBIDS](https://github.com/lazybids/lazybids) as its core io-library.

Furthermore, LazyBIDS-UI's [REST-API](https://lazybids.github.io/lazybids-ui/scalar) provides an easy way to interact with datasets on the server, and download only the parts you need, when you need them. The [LazyBIDS](https://github.com/lazybids/lazybids) library showcases how a remote dataset can be accessed in the same way you would access a local dataset.

Finally, LazyBIDS-UI is almost fully written in Python, and aims to keep things simple. Making it easy to modify LazyBIDS-UI to your specific needs. The combination of [jinja](https://jinja.palletsprojects.com/en/3.1.x/) html templates, with [htmx](https://htmx.org) for interactions keeps things simple, responsive and extensability.  
Because all assets are availble both in html and throught the [REST-API](https://lazybids.github.io/lazybids-ui/scalar), extensions can even be implemented in frontend frameworks like Angular, React or Vue. Simply:  
- Create an [htmx](https://htmx.org) enabled div where you'd like your plugin to appear
- Link to your frontend with the right url/parameters
- Query the API for the data you need
- Voilà.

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
The container requires OIDC for remote access and is ephemeral. Mount /data to persist the catalogue.

## Features

- **Visual Dataset Explorer**: Easily navigate through subjects, sessions, and scans with an intuitive interface.
- **Interactive Data Viewer**: View and interact with neuroimaging data directly in your browser.
- **Metadata Management**: Explore and edit metadata associated with your BIDS datasets.
- **RESTful API**: Programmatically interact with your datasets using a comprehensive API.
- **Integration with LazyBIDS**: Seamlessly work with LazyBIDS objects and functionality.

## Documentation

For detailed documentation, including API specifications and advanced usage, please visit our [GitHub Pages](https://lazybids.github.io/lazybids-ui/).




<!---

## Quick Start

1. Install LazyBIDS-UI:
   ```bash
   pip install lazybids-ui
   ```

2. Start the LazyBIDS-UI server:
   ```bash
   lazybids-ui start
   ```

3. Open your web browser and navigate to `http://localhost:8000` to access the LazyBIDS-UI interface.

## Screenshots

[Space for screenshots/GIFs of the UI]
-->

## REST API

LazyBIDS-UI provides a comprehensive REST API for programmatic interaction with your BIDS datasets. For full API documentation, please refer to our [API Specifications](https://lazybids.github.io/lazybids-ui/scalar).

Example usage:
```python
import requests

# Get all datasets
response = requests.get('http://localhost:8000/api/datasets')
datasets = response.json()

# Get details of a specific dataset
dataset_id = datasets[0]['id']
response = requests.get(f'http://localhost:8000/api/dataset/{dataset_id}')
dataset_details = response.json()
```

## Contributing

We welcome contributions to LazyBIDS-UI! Please see our [Contributing Guidelines](CONTRIBUTING.md) for more information on how to get started.

## License

LazyBIDS-UI is released under the [Apache 2 License](LICENSE).

## Acknowledgements

LazyBIDS-UI is built upon a.o. [LazyBIDS](https://github.com/lazybids/lazybids), [SimpleITK](https://simpleitk.org), [niivue](https://niivue.github.io/niivue), and is inspired by the BIDS standard and community.

<video src='https://github.com/user-attachments/assets/788e5721-21e4-49a3-9641-de5d187a42bc' width=180/>

[Workspace preview, setup, recovery and 24-second trailer](docs/workspace.md)

## Viewer releases

Run the [open-data reference checks](validation/README.md) and review the visual pairs before tagging a release. The guide includes the local version-tag hook.
