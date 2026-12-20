"""Gold dataset format and validation for QA evaluation.

This module provides:
- Gold dataset format definitions
- Data validation logic
- Validation report generation
- Statistics and recommendations
"""

from dataclasses import dataclass, field
from typing import Literal, Optional
from pathlib import Path
import json
import re


# ============ Data Models ============

@dataclass(frozen=True)
class GoldEvidence:
    """Gold evidence for a positive example."""
    doc_id: str
    location: str
    quote: str
    annotator: str
    reviewer: str

    def validate(self) -> list[str]:
        """Validate gold evidence fields."""
        errors = []
        
        # Check quote length (must be <= 60 characters)
        if len(self.quote) > 60:
            errors.append(f"Quote exceeds 60 characters: {len(self.quote)} chars")
        
        # Check required fields
        if not self.doc_id.strip():
            errors.append("Missing required field: doc_id")
        if not self.location.strip():
            errors.append("Missing required field: location")
        if not self.quote.strip():
            errors.append("Missing required field: quote")
        if not self.annotator.strip():
            errors.append("Missing required field: annotator")
        if not self.reviewer.strip():
            errors.append("Missing required field: reviewer")
        
        return errors
    
    def get_segment_info(self) -> tuple[str, str]:
        """Extract document ID and location for cross-segment checking."""
        return self.doc_id.strip(), self.location.strip()
    
    def is_cross_segment(self) -> bool:
        """Check if the location indicates a cross-segment quote.
        
        Cross-segment locations include ranges like 'p15-p16', 'r1-r5', etc.
        """
        # Check if location contains a range separator
        if '-' in self.location:
            parts = self.location.split('-')
            if len(parts) > 1:
                # Check if both parts look like valid locations
                if parts[0].strip() and parts[1].strip():
                    return True
        
        # Check for comma-separated locations
        if ',' in self.location:
            return True
        
        return False


@dataclass(frozen=True)
class PositiveExample:
    """A positive QA example with gold evidence."""
    question: str
    category: str
    gold_evidence: GoldEvidence
    key_facts: list[str]
    source_tags: list[str]
    split: Literal["dev", "test"]

    def validate(self) -> list[str]:
        """Validate positive example."""
        errors = []
        
        # Validate split
        if self.split not in ("dev", "test"):
            errors.append(f"Invalid split value: {self.split}. Must be 'dev' or 'test'")
        
        # Validate gold evidence
        errors.extend(self.gold_evidence.validate())
        
        return errors


@dataclass(frozen=True)
class NegativeExample:
    """A negative QA example (no依据 or irrelevant)."""
    question: str
    category: str
    negative_type: Literal["no_evidence", "irrelevant"]
    key_facts: list[str]
    source_tags: list[str]
    split: Literal["dev", "test"]

    def validate(self) -> list[str]:
        """Validate negative example."""
        errors = []
        
        # Validate split
        if self.split not in ("dev", "test"):
            errors.append(f"Invalid split value: {self.split}. Must be 'dev' or 'test'")
        
        # Validate negative_type
        if self.negative_type not in ("no_evidence", "irrelevant"):
            errors.append(f"Invalid negative_type: {self.negative_type}. Must be 'no_evidence' or 'irrelevant'")
        
        return errors


@dataclass
class ValidationResult:
    """Validation result for a dataset."""
    total_questions: int = 0
    positive_count: int = 0
    negative_count: int = 0
    
    errors: list[str] = field(default_factory=list)
    
    # Distribution statistics
    split_distribution: dict[str, int] = field(default_factory=dict)
    category_distribution: dict[str, dict[str, int]] = field(default_factory=dict)
    
    # Quality issues
    missing_fields: list[dict] = field(default_factory=list)
    quote_too_long: list[dict] = field(default_factory=list)
    cross_segment_quotes: list[dict] = field(default_factory=list)
    
    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "total_questions": self.total_questions,
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "errors": self.errors,
            "split_distribution": self.split_distribution,
            "category_distribution": self.category_distribution,
            "missing_fields": self.missing_fields,
            "quote_too_long": self.quote_too_long,
            "cross_segment_quotes": self.cross_segment_quotes,
        }
    
    def is_valid(self) -> bool:
        """Check if dataset passes validation."""
        return (len(self.errors) == 0 and 
                len(self.quote_too_long) == 0 and 
                len(self.cross_segment_quotes) == 0 and
                len(self.missing_fields) == 0)


# ============ Validation Logic ============

class GoldDatasetConfig:
    """Configuration for gold dataset validation."""
    
    MAX_QUOTE_LENGTH = 60
    REQUIRED_POSITIVE_FIELDS = [
        "question", "category", "gold_evidence", 
        "gold_evidence.doc_id", "gold_evidence.location", 
        "gold_evidence.quote", "gold_evidence.annotator", 
        "gold_evidence.reviewer", "key_facts", "source_tags", "split"
    ]
    REQUIRED_NEGATIVE_FIELDS = [
        "question", "category", "negative_type", 
        "key_facts", "source_tags", "split"
    ]
    
    def __init__(self, dataset_path: Optional[Path] = None):
        self.dataset_path = dataset_path


class GoldDataset:
    """Gold dataset loader and validator."""
    
    def __init__(self, config: GoldDatasetConfig):
        self.config = config
        self.examples: list[PositiveExample | NegativeExample] = []
        self._validation_result: ValidationResult = ValidationResult()
    
    @classmethod
    def load_from_jsonl(cls, path: Path) -> "GoldDataset":
        """Load gold dataset from JSONL file."""
        config = GoldDatasetConfig(dataset_path=path)
        instance = cls(config)
        
        with open(path, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                
                try:
                    data = json.loads(line)
                    example = instance._parse_example(data, line_num)
                    if example:
                        instance.examples.append(example)
                except json.JSONDecodeError as e:
                    instance._add_error(f"Line {line_num}: Invalid JSON - {e}")
        
        return instance
    
    def _parse_example(self, data: dict, line_num: int) -> Optional[PositiveExample | NegativeExample]:
        """Parse a single example from JSON data."""
        # Check for negative type first
        if "negative_type" in data:
            try:
                return NegativeExample(
                    question=data.get("question", ""),
                    category=data.get("category", ""),
                    negative_type=data.get("negative_type", "no_evidence"),
                    key_facts=data.get("key_facts", []),
                    source_tags=data.get("source_tags", []),
                    split=data.get("split", "dev")
                )
            except (TypeError, ValueError) as e:
                self._add_error(f"Line {line_num}: Invalid negative example - {e}")
                return None
        
        # Parse positive example
        gold_evidence_data = data.get("gold_evidence", {})
        if isinstance(gold_evidence_data, dict):
            gold_evidence = GoldEvidence(
                doc_id=gold_evidence_data.get("doc_id", ""),
                location=gold_evidence_data.get("location", ""),
                quote=gold_evidence_data.get("quote", ""),
                annotator=gold_evidence_data.get("annotator", ""),
                reviewer=gold_evidence_data.get("reviewer", "")
            )
            
            # Check for missing fields and add to validation result
            errors = gold_evidence.validate()
            for error in errors:
                if "Missing required field" in error:
                    field = error.split(":")[1].strip() if ":" in error else "unknown"
                    self._add_error(f"Line {line_num}: Missing required field '{field}' for question: {data.get('question', 'unknown')[:50]}")
            
            # Check for quote length issues
            if len(gold_evidence.quote) > 60:
                self._add_error(f"Line {line_num}: Quote exceeds 60 characters ({len(gold_evidence.quote)} chars) for question: {data.get('question', 'unknown')[:50]}")
        else:
            self._add_error(f"Line {line_num}: gold_evidence must be an object")
            return None
        
        try:
            return PositiveExample(
                question=data.get("question", ""),
                category=data.get("category", ""),
                gold_evidence=gold_evidence,
                key_facts=data.get("key_facts", []),
                source_tags=data.get("source_tags", []),
                split=data.get("split", "dev")
            )
        except (TypeError, ValueError) as e:
            self._add_error(f"Line {line_num}: Invalid positive example - {e}")
            return None
    
    def _add_error(self, error_msg: str):
        """Add an error message."""
        self._validation_result.errors.append(error_msg)
    
    def validate(self) -> ValidationResult:
        """Validate the entire dataset."""
        result = ValidationResult()
        result.total_questions = len(self.examples)
        
        for example in self.examples:
            if isinstance(example, PositiveExample):
                result.positive_count += 1
                
                # Validate split
                if example.split not in ("dev", "test"):
                    result.split_distribution["invalid"] = result.split_distribution.get("invalid", 0) + 1
                    result.errors.append(f"Question '{example.question[:50]}...': Invalid split '{example.split}'")
                else:
                    result.split_distribution[example.split] = result.split_distribution.get(example.split, 0) + 1
                
                # Validate category
                category = example.category
                result.category_distribution[category] = result.category_distribution.get(category, {"positive": 0, "negative": 0})
                result.category_distribution[category]["positive"] += 1
                
                # Validate gold evidence
                errors = example.validate()
                cross_segment = example.gold_evidence.is_cross_segment()
                
                for error in errors:
                    if "exceeds 60 characters" in error:
                        result.quote_too_long.append({
                            "question": example.question,
                            "doc_id": example.gold_evidence.doc_id,
                            "location": example.gold_evidence.location,
                            "quote_length": len(example.gold_evidence.quote),
                            "error": error
                        })
                    elif "Missing required field" in error:
                        result.missing_fields.append({
                            "question": example.question,
                            "error": error,
                            "field": error.split(":")[1].strip() if ":" in error else "unknown"
                        })
                    else:
                        result.errors.append(f"Question '{example.question[:50]}...': {error}")
                
                # Check for cross-segment quotes
                if cross_segment:
                    result.cross_segment_quotes.append({
                        "question": example.question,
                        "doc_id": example.gold_evidence.doc_id,
                        "location": example.gold_evidence.location,
                        "quote": example.gold_evidence.quote[:50] + "..." if len(example.gold_evidence.quote) > 50 else example.gold_evidence.quote
                    })
            
            elif isinstance(example, NegativeExample):
                result.negative_count += 1
                
                # Validate split
                if example.split not in ("dev", "test"):
                    result.split_distribution["invalid"] = result.split_distribution.get("invalid", 0) + 1
                    result.errors.append(f"Negative question '{example.question[:50]}...': Invalid split '{example.split}'")
                else:
                    result.split_distribution[example.split] = result.split_distribution.get(example.split, 0) + 1
                
                # Validate category
                category = example.category
                result.category_distribution[category] = result.category_distribution.get(category, {"positive": 0, "negative": 0})
                result.category_distribution[category]["negative"] += 1
                
                # Validate negative type
                errors = example.validate()
                for error in errors:
                    result.errors.append(f"Negative question '{example.question[:50]}...': {error}")
        
        return result
    
    def get_recommendations(self, result: ValidationResult) -> list[str]:
        """Generate recommendations based on validation results."""
        recommendations = []
        
        # Check for negative examples
        if result.negative_count == 0:
            recommendations.append("No negative examples found. Consider adding at least 10 negative examples per category.")
        
        # Check category balance
        for category, counts in result.category_distribution.items():
            pos = counts.get("positive", 0)
            neg = counts.get("negative", 0)
            
            if pos < 20:
                recommendations.append(f"Category '{category}' has only {pos} positive examples. Recommend at least 20.")
            
            if neg < 10:
                recommendations.append(f"Category '{category}' has only {neg} negative examples. Recommend at least 10.")
        
        # Check for long quotes
        if result.quote_too_long:
            recommendations.append(f"{len(result.quote_too_long)} quotes exceed 60 characters. Consider shortening them.")
        
        # Check for cross-segment quotes
        if result.cross_segment_quotes:
            recommendations.append(f"{len(result.cross_segment_quotes)} quotes span multiple segments. Gold evidence should be from a single segment.")
        
        # Check split distribution
        if result.split_distribution:
            total = sum(result.split_distribution.values())
            if "dev" in result.split_distribution and "test" in result.split_distribution:
                dev_ratio = result.split_distribution["dev"] / total
                if dev_ratio < 0.1 or dev_ratio > 0.5:
                    recommendations.append(f"Dev/test split ratio is {dev_ratio:.1%}. Consider 20-30% for dev set.")
        
        return recommendations
    
    def generate_report(self, output_path: Optional[Path] = None) -> str:
        """Generate a validation report."""
        result = self.validate()
        recommendations = self.get_recommendations(result)
        
        lines = [
            "=" * 60,
            "GOLD DATASET VALIDATION REPORT",
            "=" * 60,
            "",
            "SUMMARY",
            "-" * 40,
            f"Total questions: {result.total_questions}",
            f"  Positive examples: {result.positive_count}",
            f"  Negative examples: {result.negative_count}",
            "",
            "DISTRIBUTION",
            "-" * 40,
            "Split distribution:",
        ]
        
        for split, count in sorted(result.split_distribution.items()):
            lines.append(f"  {split}: {count}")
        
        lines.extend([
            "",
            "Category distribution:",
        ])
        
        for category, counts in sorted(result.category_distribution.items()):
            lines.append(f"  {category}:")
            lines.append(f"    Positive: {counts.get('positive', 0)}")
            lines.append(f"    Negative: {counts.get('negative', 0)}")
        
        lines.extend([
            "",
            "QUALITY ISSUES",
            "-" * 40,
            f"Total errors: {len(result.errors)}",
            f"Quotes exceeding 60 chars: {len(result.quote_too_long)}",
            f"Cross-segment quotes: {len(result.cross_segment_quotes)}",
            f"Missing fields: {len(result.missing_fields)}",
        ])
        
        if result.quote_too_long:
            lines.extend([
                "",
                "Long quotes:",
            ])
            for item in result.quote_too_long[:5]:  # Show first 5
                lines.append(f"  - {item['question'][:40]}... (doc: {item['doc_id']}, location: {item['location']}, length: {item['quote_length']})")
        
        if result.cross_segment_quotes:
            lines.extend([
                "",
                "Cross-segment quotes:",
            ])
            for item in result.cross_segment_quotes[:5]:  # Show first 5
                lines.append(f"  - {item['question'][:40]}... (doc: {item['doc_id']}, location: {item['location']})")
        
        if result.missing_fields:
            lines.extend([
                "",
                "Missing required fields:",
            ])
            for item in result.missing_fields[:5]:  # Show first 5
                lines.append(f"  - {item['question'][:40]}... ({item['field']})")
        
        if recommendations:
            lines.extend([
                "",
                "RECOMMENDATIONS",
                "-" * 40,
            ])
            for i, rec in enumerate(recommendations, 1):
                lines.append(f"{i}. {rec}")
        
        if result.errors:
            lines.extend([
                "",
                "ERRORS",
                "-" * 40,
            ])
            for error in result.errors[:10]:  # Show first 10
                lines.append(f"  - {error}")
            if len(result.errors) > 10:
                lines.append(f"  ... and {len(result.errors) - 10} more errors")
        
        lines.append("")
        report = "\n".join(lines)
        
        if output_path:
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(report)
        
        return report
