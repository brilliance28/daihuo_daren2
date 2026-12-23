"""Validated public toolbox request bodies."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
TextFilter = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]


class Search(BaseModel):
    keyword: TextFilter = ""
    category: TextFilter | None = "美妆"
    days: Literal[7, 30] = 7
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=20)
    force_refresh: bool = False


class AuthorSearch(BaseModel):
    keyword: TextFilter = ""
    category_id: Literal["8", "176", "20574", "20572"] = "8"
    followers: Literal["all", "under_10k", "10k_100k", "100k_500k", "500k_plus"] = "all"
    method: Literal["all", "video", "live"] = "video"
    account_type: Literal["creator", "all"] = "creator"
    sort: Literal["default", "gmv", "sales", "followers"] = "default"
    page: int = Field(default=1, ge=1)
    force_refresh: bool = False
    remote_page: int | None = Field(default=None, ge=1)


class AuthorActivity(BaseModel):
    days: int = Field(default=30, description="7 或 30")
    page: int = Field(default=1, ge=1)
    force_refresh: bool = False

    @field_validator("days")
    @classmethod
    def validate_days(cls, value):
        if value not in (7, 30):
            raise ValueError("时间窗仅支持 7 或 30 天")
        return value


class VideoSearch(Search):
    source: Literal["commerce", "general"] = "commerce"


class ProductSearch(Search):
    price_min: float | None = Field(default=None, ge=0, le=1_000_000)
    price_max: float | None = Field(default=None, ge=0, le=1_000_000)
    min_commission: float | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def validate_price_order(self):
        if self.price_min is not None and self.price_max is not None and self.price_min > self.price_max:
            raise ValueError("最低价不能高于最高价")
        return self


class VideoInput(BaseModel):
    aweme_id: str | None = Field(default=None, max_length=160)
    video_id: str | None = Field(default=None, max_length=160)
    video_url: str | None = Field(default=None, max_length=4096)


class StoryboardInput(VideoInput):
    force_refresh: bool = False


class UnderstandingInput(VideoInput):
    custom_prompt: str | None = Field(default=None, max_length=3000)


class RewriteInput(BaseModel):
    aweme_id: Identifier | None = None
    source_text: str | None = Field(default=None, max_length=20000)
    target_product: str | None = Field(default=None, max_length=4000)
    selling_points: list[Annotated[str, StringConstraints(max_length=500)]] = Field(default_factory=list, max_length=15)
    style: str | None = Field(default=None, max_length=2000)


class AuthorAnalyzeInput(BaseModel):
    author_id: Identifier
    nickname: TextFilter | None = None
    days: Literal[7, 30] = 30
    purpose: Literal["learn", "collab", "self"] = "learn"
    force_refresh: bool = False
