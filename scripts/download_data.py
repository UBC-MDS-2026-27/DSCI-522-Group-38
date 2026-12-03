
"""Download the Vancouver building permits dataset.

Downloads the CSV only if it does not already exist
in the specified raw data folder.
"""

import os

import click
import requests


@click.command()
@click.option(
    '--url',
    type=str,
    required=True,
    help='URL of the dataset to download.',
)
@click.option(
    '--write-to',
    type=click.Path(file_okay=False),
    required=True,
    help='Folder to save the raw data in (created if it does not exist).',
)
def main(url, write_to):
    """Download the dataset if it does not already exist."""

    os.makedirs(write_to, exist_ok=True)

    file_path = os.path.join(write_to, 'raw_data.csv')

    # Skip downloading if the file already exists
    if os.path.exists(file_path):
        click.echo(f'Dataset already exists at {file_path}. Skipping download.')
        return

    # Download the dataset
    response = requests.get(url, timeout=60)
    response.raise_for_status()

    with open(file_path, 'wb') as f:
        f.write(response.content)

    click.echo(f'Dataset successfully downloaded to {file_path}')


if __name__ == '__main__':
    main()
