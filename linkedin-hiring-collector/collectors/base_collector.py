"""
Abstract Base Collector class defining the standard interface for all collection tiers.
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Any

class BaseCollector(ABC):
    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def collect(self, queries: List[str]) -> List[Dict[str, Any]]:
        """
        Abstract collection method. Must accept a list of search query strings
        and return a list of RawPost dictionaries:
        {
            "post_url": str,
            "text": str,
            "author_name": str,
            "author_location": str,
            "posted_date": str,
            "source": str
        }
        """
        pass
