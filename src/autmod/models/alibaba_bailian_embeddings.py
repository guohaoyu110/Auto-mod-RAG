"""Alibaba Bailian OpenAI-compatible Embeddings adapter.

This module provides a custom embeddings class that properly handles
Alibaba Bailian's API format, which differs from standard OpenAI embeddings.
"""

from __future__ import annotations

import logging
import asyncio
from typing import Any, Dict, List, Optional

from langchain_openai import OpenAIEmbeddings
from langchain_core.embeddings import Embeddings
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class AlibabaBailianEmbeddings(OpenAIEmbeddings):
    """Alibaba Bailian specific embeddings adapter.
    
    Handles the API format differences between standard OpenAI and Alibaba Bailian:
    - Bailian accepts both string and list of strings for 'input' parameter
    - Proper handling of model name and parameters
    """
    
    model_name: str = "text-embedding-v3"
    """Model name to use."""
    
    async def aembed_documents(self, texts: List[str]) -> List[List[float]]:
        """Asynchronously embed a list of documents.
        
        Args:
            texts: List of text documents to embed
            
        Returns:
            List of embeddings, one for each text
        """
        # Alibaba Bailian accepts list of strings directly
        # Format: {"input": ["text1", "text2"], "model": "text-embedding-v3"}
        try:
            # Use the parent's implementation but ensure proper formatting
            # Alibaba Bailian's OpenAI-compatible API accepts the standard format
            # but may have specific requirements for the input field
            
            # Build the request payload
            payload: Dict[str, Any] = {
                "input": texts,
                "model": self.model,
            }
            
            # Add extra parameters if provided
            if self.embed_query is not None:
                # Use custom embed_query if available
                pass
                
            # Make the API call using the base class method
            # but ensure we handle the response correctly
            result = await self._aget_embedding_with_retry(payload)
            return result
            
        except Exception as e:
            logger.error(f"Alibaba Bailian embedding failed: {e}")
            raise
    
    def _get_embedding_with_retry(
        self, 
        payload: Dict[str, Any]
    ) -> List[List[float]]:
        """Synchronous embedding with retry logic."""
        import time
        max_retries = 3
        base_delay = 1.0
        
        for attempt in range(max_retries):
            try:
                # Use the base class's _embedding_func
                # but with custom payload formatting
                response = self.client.create(**payload)
                
                # Parse response
                if hasattr(response, 'data'):
                    embeddings = []
                    for item in response.data:
                        if hasattr(item, 'embedding'):
                            embeddings.append(item.embedding)
                    return embeddings
                else:
                    raise ValueError(f"Unexpected response format: {response}")
                    
            except Exception as e:
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"Embedding failed (attempt {attempt + 1}), retrying in {delay}s")
                    time.sleep(delay)
                else:
                    raise
        
        raise RuntimeError("Failed to get embedding after retries")
    
    async def _aget_embedding_with_retry(
        self,
        payload: Dict[str, Any]
    ) -> List[List[float]]:
        """Asynchronous embedding with retry logic."""
        import asyncio
        
        max_retries = 3
        base_delay = 1.0
        
        for attempt in range(max_retries):
            try:
                # Use async client
                response = await self.async_client.create(**payload)
                
                # Parse response
                if hasattr(response, 'data'):
                    embeddings = []
                    for item in response.data:
                        if hasattr(item, 'embedding'):
                            embeddings.append(item.embedding)
                    return embeddings
                else:
                    raise ValueError(f"Unexpected response format: {response}")
                    
            except Exception as e:
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"Async embedding failed (attempt {attempt + 1}), retrying in {delay}s")
                    await asyncio.sleep(delay)
                else:
                    raise
        
        raise RuntimeError("Failed to get async embedding after retries")


class AlibabaBailianOpenAIEmbeddings(Embeddings):
    """Direct implementation of Alibaba Bailian embeddings.
    
    Bypasses langchain-openai's OpenAIEmbeddings to handle Bailian's
    specific API requirements directly.
    """
    
    api_key: str
    api_base: str
    model: str = "text-embedding-v3"
    timeout: int = 60
    
    def __init__(
        self,
        api_key: str,
        api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        model: str = "text-embedding-v3",
        **kwargs
    ):
        self.api_key = api_key
        self.api_base = api_base
        self.model = model
        super().__init__(**kwargs)
        
        # Import OpenAI client
        try:
            from openai import AsyncOpenAI, OpenAI
            self.client = OpenAI(
                api_key=self.api_key,
                base_url=self.api_base,
                timeout=self.timeout,
            )
            self.async_client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.api_base,
                timeout=self.timeout,
            )
        except ImportError as e:
            raise ImportError(
                "Please install openai package: `pip install openai`"
            ) from e
    
    def _embed(self, texts: List[str]) -> List[List[float]]:
        """Synchronous embedding."""
        try:
            response = self.client.embeddings.create(
                model=self.model,
                input=texts
            )
            
            embeddings = [item.embedding for item in response.data]
            return embeddings
            
        except Exception as e:
            logger.error(f"Alibaba Bailian embedding failed: {e}")
            raise
    
    async def _aembed(self, texts: List[str]) -> List[List[float]]:
        """Asynchronous embedding."""
        try:
            response = await self.async_client.embeddings.create(
                model=self.model,
                input=texts
            )
            
            embeddings = [item.embedding for item in response.data]
            return embeddings
            
        except Exception as e:
            logger.error(f"Alibaba Bailian async embedding failed: {e}")
            raise
    
    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Embed a list of documents."""
        return self._embed(texts)
    
    def embed_query(self, text: str) -> List[float]:
        """Embed a single query text."""
        return self._embed([text])[0]
    
    async def aembed_documents(self, texts: List[str]) -> List[List[float]]:
        """Asynchronously embed a list of documents."""
        return await self._aembed(texts)
    
    async def aembed_query(self, text: str) -> List[float]:
        """Asynchronously embed a single query text."""
        result = await self._aembed([text])
        return result[0]
