"""Simple page-by-page lists: page numbers, previous and next."""

from dataclasses import dataclass, field
from math import ceil
from urllib.parse import urlencode

PER_PAGE = 25


@dataclass
class Pager:
    page: int
    total: int
    path: str
    params: dict = field(default_factory=dict)  # the page's other filters, kept in every link
    per_page: int = PER_PAGE

    def __post_init__(self):
        self.pages = max(1, ceil(self.total / self.per_page))
        self.page = min(max(1, self.page), self.pages)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    @property
    def first_item(self) -> int:
        return self.offset + 1 if self.total else 0

    @property
    def last_item(self) -> int:
        return min(self.offset + self.per_page, self.total)

    def url(self, page: int) -> str:
        query = {k: v for k, v in self.params.items() if v not in ("", None)}
        if page > 1:
            query["page"] = page
        return self.path + (f"?{urlencode(query)}" if query else "")

    def window(self) -> list[int | None]:
        """Page numbers to show, with None where a gap ("…") goes: 1 … 4 5 6 … 12."""
        if self.pages <= 7:
            return list(range(1, self.pages + 1))
        keep = {1, self.pages} | set(range(self.page - 1, self.page + 2))
        out: list[int | None] = []
        for n in range(1, self.pages + 1):
            if n in keep:
                out.append(n)
            elif out and out[-1] is not None:
                out.append(None)
        return out
