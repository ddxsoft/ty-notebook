from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession


class KnowledgeBaseService:
    def __init__(self, session: AsyncSession):
        self.session = session
        from app.config import config

        if config.is_local:
            from app.retriever.sqlite_documents import SQLiteDocumentRetriever

            self.document_retriever = SQLiteDocumentRetriever(session)
        else:
            from app.retriever.documents_hybrid_search import (
                DocumentHybridSearchRetriever,
            )

            self.document_retriever = DocumentHybridSearchRetriever(session)

    async def search_documents(
        self,
        query_text: str,
        search_space_id: int,
        top_k: int = 10,
        document_type: str | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict]:
        return await self.document_retriever.hybrid_search(
            query_text=query_text,
            top_k=top_k,
            search_space_id=search_space_id,
            document_type=document_type,
            start_date=start_date,
            end_date=end_date,
        )
