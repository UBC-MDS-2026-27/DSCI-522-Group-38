"""Fit and evaluate the Team 38 building permit regression models.

The script consumes the frozen train/test files from validate_split_data.py.
No raw-data preparation, train/test splitting, or exploratory analysis is done here.
"""

from pathlib import Path

import click
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import cross_validate
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

TARGET = "PermitElapsedDays"
NUMERIC = ["ProjectValue"]
CATEGORICAL = ["TypeOfWork", "PermitCategory", "PropertyUse", "GeoLocalArea"]
FEATURES = NUMERIC + CATEGORICAL
REQUIRED = set(FEATURES + [TARGET])


def read_partition(path: Path, name: str) -> pd.DataFrame:
    """Read an already-cleaned partition and check the modeling columns."""
    try:
        data = pd.read_csv(path)
    except (OSError, UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise click.ClickException(f"Could not read {name} CSV: {exc}") from exc

    if data.empty:
        raise click.ClickException(f"{name.capitalize()} CSV is empty.")
    missing = REQUIRED.difference(data.columns)
    if missing:
        raise click.ClickException(f"{name.capitalize()} CSV lacks columns: {sorted(missing)}")

    for column in [*NUMERIC, TARGET]:
        data[column] = pd.to_numeric(data[column], errors="coerce")
        if data[column].isna().any() or not np.isfinite(data[column]).all():
            raise click.ClickException(f"{name.capitalize()} {column} must be numeric and finite.")
        if (data[column] < 0).any():
            raise click.ClickException(f"{name.capitalize()} {column} must be nonnegative.")
    return data


def build_models() -> dict[str, object]:
    """Preserve the two models and preprocessing used in the Quarto report."""
    numeric_pipeline = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("log", FunctionTransformer(np.log1p, feature_names_out="one-to-one")),
            ("scale", StandardScaler()),
        ]
    )
    categorical_pipeline = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="constant", fill_value="Unknown")),
            ("onehot", OneHotEncoder(handle_unknown="infrequent_if_exist", max_categories=15)),
        ]
    )
    preprocessor = ColumnTransformer(
        [
            ("numeric", numeric_pipeline, NUMERIC),
            ("categorical", categorical_pipeline, CATEGORICAL),
        ]
    )
    return {
        "Baseline": DummyRegressor(strategy="mean"),
        "Linear regression": Pipeline(
            [("preprocessor", preprocessor), ("model", LinearRegression())]
        ),
    }


@click.command()
@click.option(
    "--train-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Training CSV produced by validate_split_data.py.",
)
@click.option(
    "--test-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Held-out test CSV produced by validate_split_data.py.",
)
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
    help="Directory for figures/ and tables/ output subdirectories.",
)
@click.option(
    "--seed",
    default=42,
    show_default=True,
    type=click.IntRange(0, 2**32 - 1),
    help="Random seed (models/CV are deterministic with these settings).",
)
def main(train_file: Path, test_file: Path, output_dir: Path, seed: int) -> None:
    """Evaluate the baseline and linear model; save report-ready artifacts."""
    if train_file.resolve() == test_file.resolve():
        raise click.ClickException("Training and test input paths must be different.")

    # Reproducible if a stochastic operation is introduced later. Current
    # linear regression and default unshuffled five-fold CV are deterministic.
    np.random.seed(seed)

    train = read_partition(train_file, "training")
    test = read_partition(test_file, "test")
    if len(train) < 5:
        raise click.ClickException("At least five training rows are required for 5-fold CV.")
    if len(test) < 2:
        raise click.ClickException("At least two test rows are required for test R².")

    x_train, y_train = train[FEATURES], train[TARGET]
    x_test, y_test = test[FEATURES], test[TARGET]
    models = build_models()

    # Pipeline is refitted in every CV training fold; no test data are used.
    scoring = {"MAE": "neg_mean_absolute_error", "RMSE": "neg_root_mean_squared_error", "R2": "r2"}
    cv_rows = []
    for name, model in models.items():
        scores = cross_validate(model, x_train, y_train, cv=5, scoring=scoring)
        cv_rows.append(
            {
                "Model": name,
                "CV MAE (days)": -scores["test_MAE"].mean(),
                "CV RMSE (days)": -scores["test_RMSE"].mean(),
                "CV R²": scores["test_R2"].mean(),
            }
        )
    cv_results = pd.DataFrame(cv_rows)

    # The held-out test set is used once for the pre-specified two-model comparison.
    test_rows = []
    predictions = {}
    for name, model in models.items():
        model.fit(x_train, y_train)
        predicted = model.predict(x_test)
        predictions[name] = predicted
        test_rows.append(
            {
                "Model": name,
                "Test MAE (days)": mean_absolute_error(y_test, predicted),
                "Test RMSE (days)": np.sqrt(mean_squared_error(y_test, predicted)),
                "Test R²": r2_score(y_test, predicted),
            }
        )
    test_results = pd.DataFrame(test_rows)

    pred = predictions["Linear regression"]
    residuals = np.asarray(y_test) - pred
    summary = pd.Series(
        {
            "Test observations": len(y_test),
            "Underpredicted observations": int((residuals > 0).sum()),
            "Overpredicted observations": int((residuals < 0).sum()),
            "Median absolute error (days)": float(np.median(np.abs(residuals))),
            "Median residual (days)": float(np.median(residuals)),
            "Mean residual (days)": float(np.mean(residuals)),
            "Negative predictions": int((pred < 0).sum()),
            "Minimum predicted time (days)": float(np.min(pred)),
            "Maximum predicted time (days)": float(np.max(pred)),
        }
    )

    fig_dir = output_dir / "figures"
    table_dir = output_dir / "tables"
    fig_dir.mkdir(parents=True, exist_ok=True)
    table_dir.mkdir(parents=True, exist_ok=True)
    cv_results.to_csv(table_dir / "cv_results.csv", index=False)
    test_results.to_csv(table_dir / "test_results.csv", index=False)
    summary.rename_axis("Statistic").to_frame("Value").to_csv(
        table_dir / "prediction_diagnostics.csv"
    )

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.scatter(pred, residuals, s=12, alpha=0.2, color="steelblue")
    ax.axhline(0, ls="--", color="darkred", lw=2)
    ax.set(
        xlabel="Predicted processing time (days)",
        ylabel="Residual: actual − predicted (days)",
        title="Residuals versus predicted processing time",
    )
    fig.tight_layout()
    fig.savefig(fig_dir / "residuals.png", dpi=150, bbox_inches="tight")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 6))
    ax.scatter(y_test, pred, s=12, alpha=0.2, color="steelblue")
    limits = [min(np.min(y_test), np.min(pred)), max(np.max(y_test), np.max(pred))]
    ax.plot(limits, limits, ls="--", color="darkred", lw=2, label="Perfect prediction")
    ax.set(
        xlabel="Actual processing time (days)",
        ylabel="Predicted processing time (days)",
        title="Actual versus predicted processing time",
    )
    ax.legend()
    fig.tight_layout()
    fig.savefig(fig_dir / "actual_vs_predicted.png", dpi=150, bbox_inches="tight")
    plt.close(fig)

    click.echo(f"Training observations: {len(train):,}; test observations: {len(test):,}")
    click.echo("Five-fold training cross-validation:")
    click.echo(cv_results.round(3).to_string(index=False))
    click.echo("Held-out test evaluation:")
    click.echo(test_results.round(3).to_string(index=False))
    click.echo(f"Saved model figures to {fig_dir}")
    click.echo(f"Saved model tables to {table_dir}")


if __name__ == "__main__":
    main()
