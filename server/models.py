
from pydantic import BaseModel
from typing import Optional


class ReleaseInfo(BaseModel):
    platform: str
    version: str
    version_code: int
    release_date: str
    description: str
    filename: str
    download_url: str
    sha256: str
    mandatory: bool = False


class UpdateResponse(BaseModel):
    app: str
    platform: str
    current_version: str
    latest_version: str
    update_available: bool
    release: Optional[ReleaseInfo] = None
