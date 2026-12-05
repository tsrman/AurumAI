from typing import Annotated, Optional
from uuid import UUID

from pydantic import BaseModel, StringConstraints

FolderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class FolderCreate(BaseModel):
    name: FolderName
    parentId: Optional[UUID] = None


class FolderUpdate(BaseModel):
    name: Optional[FolderName] = None
    # Omitted keeps the folder where it is; an explicit null moves it to the top.
    parentId: Optional[UUID] = None


class FolderResponse(BaseModel):
    id: str
    name: str
    parentId: Optional[str]
    conversationCount: int = 0


class ConversationFolderAssignment(BaseModel):
    folderId: Optional[UUID]
