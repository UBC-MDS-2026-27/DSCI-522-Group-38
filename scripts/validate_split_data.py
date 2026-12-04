"""Validate the Vancouver permit CSV and save reproducible train/test datasets."""

import warnings
from pathlib import Path

import click
import numpy as np
import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaErrors
from sklearn.model_selection import train_test_split

COLUMN_MAPPING = {
    "permitnumber": "PermitNumber",
    "projectvalue": "ProjectValue",
    "typeofwork": "TypeOfWork",
    "permitcategory": "PermitCategory",
    "propertyuse": "PropertyUse",
    "geolocalarea": "GeoLocalArea",
    "permitelapseddays": "PermitElapsedDays",
}
TARGET = "PermitElapsedDays"
IDENTIFIER = "PermitNumber"
CATEGORY_LEVELS = {
    "TypeOfWork": {
        "Addition / Alteration",
        "Demolition / Deconstruction",
        "New Building",
        "Outdoor Uses (No Buildings Proposed)",
        "Salvage and Abatement",
        "Temporary Building / Structure",
    },
    "PermitCategory": {
        "New Build - Low Density Housing",
        "New Build - Standalone Laneway",
        "Renovation - Commercial/ Mixed Use - Lower Complexity",
        "Renovation - Residential - Lower Complexity",
    },
    "GeoLocalArea": {
        "Arbutus Ridge",
        "Downtown",
        "Dunbar-Southlands",
        "Fairview",
        "Grandview-Woodland",
        "Hastings-Sunrise",
        "Kensington-Cedar Cottage",
        "Kerrisdale",
        "Killarney",
        "Kitsilano",
        "Marpole",
        "Mount Pleasant",
        "Oakridge",
        "Renfrew-Collingwood",
        "Riley Park",
        "Shaughnessy",
        "South Cambie",
        "Strathcona",
        "Sunset",
        "Victoria-Fraserview",
        "West End",
        "West Point Grey",
    },
}
PROPERTY_USE_LEVELS = {
    "Agricultural Uses",
    "Cultural/Recreational Uses",
    "Deposition or Extraction Uses",
    "Dwelling Uses",
    "Institutional Uses",
    "Live-Work Uses",
    "Manufacturing Uses",
    "Mural",
    "Office Uses",
    "Parking Uses",
    "Retail Uses",
    "Service Uses",
    "Transportation and Storage Uses",
    "Utility and Communication Uses",
    "Wholesale Uses",
}
CATEGORICAL_COLUMNS = [
    "TypeOfWork",
    "PermitCategory",
    "PropertyUse",
    "GeoLocalArea",
]
# Allow a small increase over missing rates in the repository snapshot.
MAX_MISSING = {
    "TypeOfWork": 0.00,
    "PermitCategory": 0.50,
    "PropertyUse": 0.01,
    "GeoLocalArea": 0.02,
}
# Review thresholds chosen against the repository snapshot.
CORRELATION_LIMIT = 0.90


def valid_property_use(value):
    """Check each use in a comma-separated property use field."""
    return all(use.strip() in PROPERTY_USE_LEVELS for use in value.split(","))


def validate_training_data(train):
    """Check target distribution and correlations in the training partition."""
    days = train[TARGET]
    median_days = days.median()
    p90_days = days.quantile(0.90)
    click.echo(f"Training target: median={median_days:g}, p90={p90_days:g} days.")
    if not (50 <= median_days <= 125 and 200 <= p90_days <= 450):
        warnings.warn(
            "Training target distribution is outside its expected range.",
            stacklevel=2,
        )

    feature_blocks = {"ProjectValue": np.log1p(train[["ProjectValue"]])}
    for name in CATEGORICAL_COLUMNS:
        feature_blocks[name] = pd.get_dummies(
            train[name], dummy_na=train[name].isna().any(), dtype=float
        )

    encoded = pd.concat(feature_blocks, axis=1)
    encoded = encoded.loc[:, encoded.nunique() > 1]
    if encoded.empty or days.nunique() < 2:
        raise click.ClickException(
            "Training data lack variation for correlation checks."
        )

    target_corr = encoded.corrwith(days).abs()
    high_target_corr = target_corr[target_corr.ge(CORRELATION_LIMIT)]
    if not high_target_corr.empty:
        label = high_target_corr.idxmax()
        warnings.warn(
            f"High training feature-target correlation: {label!r}, "
            f"|r|={high_target_corr[label]:.2f}. Review possible leakage.",
            stacklevel=2,
        )

    feature_corr = encoded.corr().abs()
    source_columns = encoded.columns.get_level_values(0).to_numpy()
    cross_feature_pairs = source_columns[:, None] != source_columns[None, :]
    upper_triangle = np.triu(np.ones(feature_corr.shape, dtype=bool), k=1)
    high_pairs = feature_corr.where(cross_feature_pairs & upper_triangle)
    row_indexes, col_indexes = np.where(high_pairs.ge(CORRELATION_LIMIT))
    for row, col in zip(row_indexes, col_indexes):
        warnings.warn(
            f"High training feature-feature correlation: {encoded.columns[row]!r} "
            f"and {encoded.columns[col]!r}, |r|={feature_corr.iat[row, col]:.2f}.",
            stacklevel=2,
        )


@click.command()
@click.option(
    "--input-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Path to the semicolon-delimited raw permit CSV.",
)
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
    help="Directory for the cleaned training and test CSV files.",
)
@click.option(
    "--test-size",
    type=click.FloatRange(0, 1, min_open=True, max_open=True),
    default=0.20,
    show_default=True,
    help="Fraction of rows to reserve for testing.",
)
@click.option(
    "--seed",
    type=click.IntRange(0, 2**32 - 1),
    default=42,
    show_default=True,
    help="Random seed for the train/test split.",
)
def main(input_file, output_dir, test_size, seed):
    """Clean, validate and split the Vancouver building permit snapshot."""
    if input_file.suffix.lower() != ".csv":
        raise click.ClickException("The input must be a .csv file.")
    try:
        raw = pd.read_csv(input_file, sep=";", skip_blank_lines=False)
    except (
        OSError,
        UnicodeError,
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
    ) as exc:
        raise click.ClickException(f"Cannot read the input CSV: {exc}") from exc

    missing_columns = set(COLUMN_MAPPING).difference(raw.columns)
    if missing_columns:
        raise click.ClickException(
            f"Missing raw columns: {', '.join(sorted(missing_columns))}. "
            "Check the source file and its semicolon delimiter."
        )
    if raw.empty or raw.isna().all(axis=1).any():
        raise click.ClickException("The input is empty or contains blank observations.")

    data = raw[list(COLUMN_MAPPING)].rename(columns=COLUMN_MAPPING).copy()
    for name in [IDENTIFIER, *CATEGORICAL_COLUMNS]:
        text = data[name].astype("string").str.strip()
        data[name] = text.mask(text.eq(""))

    for name in ["ProjectValue", TARGET]:
        try:
            data[name] = pd.to_numeric(data[name], errors="raise").astype("float64")
        except (TypeError, ValueError) as exc:
            raise click.ClickException(f"{name} must be numeric: {exc}") from exc

    categorical_schema = {}
    for name in CATEGORICAL_COLUMNS:
        allowed = (
            pa.Check(valid_property_use, element_wise=True)
            if name == "PropertyUse"
            else pa.Check.isin(sorted(CATEGORY_LEVELS[name]))
        )
        categorical_schema[name] = pa.Column("string", allowed, nullable=True)

    schema = pa.DataFrameSchema(
        {
            IDENTIFIER: pa.Column("string", unique=True),
            "ProjectValue": pa.Column(float, [pa.Check(np.isfinite), pa.Check.ge(0)]),
            TARGET: pa.Column(
                float,
                [
                    pa.Check(np.isfinite),
                    pa.Check.ge(0),
                    pa.Check(lambda s: s.mod(1).eq(0), error="Expected whole days."),
                ],
            ),
            **categorical_schema,
        }
    )
    try:
        data = schema.validate(data, lazy=True)
    except SchemaErrors as exc:
        raise click.ClickException(f"Structural validation failed:\n{exc}") from exc

    for name in CATEGORICAL_COLUMNS:
        missing_rate = data[name].isna().mean()
        if missing_rate > MAX_MISSING[name]:
            raise click.ClickException(
                f"{name} is {missing_rate:.2%} missing. Limit: {MAX_MISSING[name]:.0%}."
            )
        if data[name].nunique() < 2:
            raise click.ClickException(
                f"{name} must have at least two observed levels."
            )

    for name, limit in {"ProjectValue": 2_000_000_000, TARGET: 3650}.items():
        count = data[name].gt(limit).sum()
        if count:
            warnings.warn(f"{name} has {count} value(s) above {limit:,}.", stacklevel=2)

    data[TARGET] = data[TARGET].astype("int64")
    try:
        train, test = train_test_split(data, test_size=test_size, random_state=seed)
    except ValueError as exc:
        raise click.ClickException(f"Cannot split the dataset: {exc}") from exc

    validate_training_data(train)
    output_paths = {
        output_dir / "permits_train.csv": train,
        output_dir / "permits_test.csv": test,
    }
    if any(path.resolve() == input_file.resolve() for path in output_paths):
        raise click.ClickException("The output files must differ from the input file.")

    output_dir.mkdir(parents=True, exist_ok=True)
    for path, partition in output_paths.items():
        partition.drop(columns=IDENTIFIER).to_csv(path, index=False)
        click.echo(f"Saved {len(partition):,} observations to {path}.")


if __name__ == "__main__":
    main()
