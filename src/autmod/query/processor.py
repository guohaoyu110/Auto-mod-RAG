"""Question processor for task 6.1 - vehicle alias replacement.

Implements vehicle alias replacement for questions, reusing the same rules as task 3.2.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from autmod.store.catalog import VehicleAliasTable, AliasHit, load_vehicle_alias_file


class QuestionProcessor:
    """Process questions with vehicle alias replacement."""
    
    def __init__(self, alias_file: str | Path = "config/vehicle_aliases.yaml"):
        """Initialize the question processor.
        
        Args:
            alias_file: Path to the vehicle aliases YAML file.
        """
        # Use in-memory SQLite database
        self.alias_table = VehicleAliasTable(":memory:")
        # Load YAML file into the table
        try:
            self.alias_table.load_file(alias_file)
        except Exception as e:
            print(f"Warning: Could not load alias file {alias_file}: {e}")
    
    def close(self) -> None:
        """Close the database connection."""
        self.alias_table.close()
    
    def __enter__(self) -> QuestionProcessor:
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
    
    def replace_vehicle_aliases(self, question: str) -> tuple[str, list[AliasHit]]:
        """Replace vehicle names in question with standard names.
        
        Args:
            question: Original question text.
            
        Returns:
            Tuple of (question_with_standard_names, list_of_hits).
        """
        hits = self.alias_table.find_vehicle_aliases(question)
        
        if not hits:
            return question, []
        
        result = []
        pos = 0
        for hit in hits:
            result.append(question[pos:hit.start])
            result.append(hit.canonical_model)
            pos = hit.end
        
        result.append(question[pos:])
        return "".join(result), hits
    
    def process_question(self, question: str) -> dict[str, Any]:
        """Process a question with alias replacement."""
        if not question or not question.strip():
            return {
                "original_question": question,
                "question_with_aliases_replaced": question,
                "aliases_found": [],
                "status": "no_vehicle_detected",
            }
        
        standard_question, hits = self.replace_vehicle_aliases(question)
        
        return {
            "original_question": question,
            "question_with_aliases_replaced": standard_question,
            "aliases_found": hits,
            "status": "success" if hits else "no_vehicle_detected",
        }


def process_question_demo() -> None:
    """Demo of question processing."""
    test_questions = [
        "我想给Land Rover Defender 90装一个货架",
        "FJ40的轮毂尺寸是多少？",
        "这个零件适配FJ62吗？",
        "普通家用轿车的保养周期",
    ]
    
    with QuestionProcessor("config/vehicle_aliases.yaml") as processor:
        for q in test_questions:
            result = processor.process_question(q)
            print(f"Original: {result['original_question']}")
            print(f"Processed: {result['question_with_aliases_replaced']}")
            print(f"Aliases found: {[h.canonical_model for h in result['aliases_found']]}")
            print(f"Status: {result['status']}")
            print()


if __name__ == "__main__":
    process_question_demo()
