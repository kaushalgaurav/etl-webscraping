"""Request and response shapes for /uploads (spec §6)."""
from pydantic import BaseModel, Field


class FileAnnounced(BaseModel):
    name: str = Field(description="The file's name as picked; folders are dropped.",
                      examples=["district_data.xlsx"])
    size: int = Field(ge=0, description="Size in bytes, as the browser reports it.",
                      examples=[48213])


class CreateRequest(BaseModel):
    files: list[FileAnnounced] = Field(description="Every picked file (up to 20).")


class UploadLink(BaseModel):
    url: str = Field(description="Where the browser sends the file.")
    fields: dict[str, str] = Field(description=(
        "Form fields to send first, then the file as field `file`, as multipart/form-data. "
        "Empty for the local route."))


class CreatedFile(BaseModel):
    file_id: str
    name: str = Field(description="The cleaned name the file is shown and stored under.")
    upload: UploadLink


class CreatedUpload(BaseModel):
    upload_id: str
    expires_at: str | None = Field(description="Unsaved uploads are deleted after this.")
    files: list[CreatedFile]


class StartRequest(BaseModel):
    skip: list[str] = Field(default_factory=list, description=(
        "file_id of files that didn't reach storage and should not be read."))
