"""Create training-only exploratory analysis artifacts for Team 38."""

from pathlib import Path

import click
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

TARGET = "PermitElapsedDays"
REQUIRED_COLUMNS = {TARGET, "ProjectValue", "TypeOfWork"}


@click.command()
@click.option(
    "--input-file",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Path to the training CSV produced by validate_split_data.py.",
)
@click.option(
    "--output-dir",
    required=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory for EDA outputs (figures/ and tables/ subdirectories).",
)
@click.option(
    "--seed",
    default=42,
    show_default=True,
    type=int,
    help="Random seed used to sample training observations for the scatterplot.",
)
def main(input_file: Path, output_dir: Path, seed: int) -> None:
    """Summarize and visualize building permit training records only."""
    try:
        train = pd.read_csv(input_file)
    except (OSError, UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise click.ClickException(f"Could not read training CSV: {exc}") from exc

    missing = REQUIRED_COLUMNS.difference(train.columns)
    if missing:
        raise click.ClickException(f"Missing required columns: {sorted(missing)}")
    if train.empty:
        raise click.ClickException("Training CSV is empty.")

    train[TARGET] = pd.to_numeric(train[TARGET], errors="coerce")
    train["ProjectValue"] = pd.to_numeric(train["ProjectValue"], errors="coerce")
    if train[TARGET].isna().any() or train["ProjectValue"].isna().any():
        raise click.ClickException("Target and project value must be numeric and nonmissing.")
    if (train[TARGET] < 0).any() or (train["ProjectValue"] < 0).any():
        raise click.ClickException("Target and project value must be nonnegative.")

    fig_dir = output_dir / "figures"
    table_dir = output_dir / "tables"
    fig_dir.mkdir(parents=True, exist_ok=True)
    table_dir.mkdir(parents=True, exist_ok=True)

    # Match the original report's training-only descriptive statistics.
    summary = (
        train[TARGET]
        .describe(percentiles=[0.50, 0.90, 0.95])
        .loc[["count", "mean", "50%", "90%", "95%", "max"]]
        .rename({"50%": "median", "90%": "90th percentile", "95%": "95th percentile"})
        .rename_axis("Statistic")
        .to_frame("Value")
        .round(2)
    )
    summary.to_csv(table_dir / "duration_summary.csv")

    days = train[TARGET]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    axes[0].hist(days, bins=60, color="steelblue", edgecolor="white")
    axes[0].set(
        title="Full Distribution",
        xlabel="Processing Time (Days)",
        ylabel="Number of Permits",
    )
    axes[1].hist(days, bins=60, range=(0, 500), color="steelblue", edgecolor="white")
    axes[1].set(
        title="Processing Times: 0–500 Days",
        xlabel="Processing Time (Days)",
        ylabel="Number of Permits",
    )
    for ax in axes:
        ax.axvline(days.median(), color="darkorange", linestyle="--", linewidth=2, label="Median")
        ax.axvline(days.mean(), color="darkred", linestyle="--", linewidth=2, label="Mean")
        ax.legend()
    fig.suptitle("Distribution of Building Permit Processing Times")
    fig.tight_layout()
    fig.savefig(fig_dir / "duration_histogram.png", dpi=150, bbox_inches="tight")
    plt.close(fig)

    # Original boxplot, excluding null work-type labels (groupby does this too).
    order = train.groupby("TypeOfWork")[TARGET].median().sort_values().index
    if len(order):
        values = [train.loc[train["TypeOfWork"].eq(category), TARGET] for category in order]
        fig, ax = plt.subplots(figsize=(11, 6))
        ax.boxplot(
            values,
            vert=False,
            tick_labels=list(order),
            showfliers=False,
            patch_artist=True,
            boxprops={"facecolor": "lightblue"},
        )
        ax.set(
            xlabel="Permit processing time (days)",
            ylabel="Type of work",
            title="Processing time by type of work",
        )
        fig.tight_layout()
        fig.savefig(fig_dir / "worktype_boxplot.png", dpi=150, bbox_inches="tight")
        plt.close(fig)
    else:
        raise click.ClickException("Cannot plot work types: no nonmissing work-type labels.")

    sample = train.sample(n=min(5000, len(train)), random_state=seed)
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.scatter(np.log1p(sample["ProjectValue"]), sample[TARGET], alpha=0.20, s=12, color="steelblue")
    ax.set(
        xlabel="log(1 + project value)",
        ylabel="Permit processing time (days)",
        title="Project value and processing time",
    )
    fig.tight_layout()
    fig.savefig(fig_dir / "project_value_scatter.png", dpi=150, bbox_inches="tight")
    plt.close(fig)

    correlation = train[["ProjectValue", TARGET]].corr(method="spearman").iloc[0, 1]
    pd.DataFrame({"Statistic": ["Spearman rank correlation"], "Value": [round(correlation, 3)]}).to_csv(
        table_dir / "project_value_correlation.csv", index=False
    )

    click.echo(f"Training observations: {len(train):,}")
    click.echo(f"Saved EDA figures to {fig_dir}")
    click.echo(f"Saved EDA tables to {table_dir}")
    click.echo(f"Spearman rank correlation (training): {correlation:.3f}")


if __name__ == "__main__":
    main()
