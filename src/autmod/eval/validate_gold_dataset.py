#!/usr/bin/env python
"""Command-line tool to validate gold dataset files.

Usage:
    python -m autmod.eval.validate_gold_dataset <input_file.jsonl> [--output report.md]
"""

import sys
from pathlib import Path

from .gold_dataset import GoldDataset, GoldDatasetConfig


def main():
    """Main entry point for the validation CLI."""
    if len(sys.argv) < 2:
        print("Usage: python -m autmod.eval.validate_gold_dataset <input_file.jsonl> [--output report.md]")
        sys.exit(1)
    
    input_path = Path(sys.argv[1])
    output_path = None
    
    # Parse optional output argument
    if len(sys.argv) >= 4 and sys.argv[2] == "--output":
        output_path = Path(sys.argv[3])
    
    # Validate input file exists
    if not input_path.exists():
        print(f"Error: Input file '{input_path}' not found")
        sys.exit(1)
    
    # Load and validate dataset
    print(f"Loading gold dataset from {input_path}...")
    dataset = GoldDataset.load_from_jsonl(input_path)
    
    print(f"Loaded {len(dataset.examples)} examples")
    
    # Generate report
    report = dataset.generate_report(output_path)
    
    # Print report to stdout
    print("\n" + "=" * 60)
    print(report)
    
    # Save to file if specified
    if output_path:
        print(f"\nReport saved to {output_path}")


if __name__ == "__main__":
    main()
