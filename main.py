"""Entry point kept at this path for the service unit (deploy/alm.service), install.sh and the docs:
`python main.py [flags]`. The code is alm/main.py; flags: `python main.py --help`."""
from alm.main import cli

if __name__ == "__main__":
    cli()
