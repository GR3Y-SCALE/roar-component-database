"""The import format (recd.json), as pydantic models. docs/import-format.md describes it in prose.

Validation is strict: unknown keys, wrong types ("2" for 2) and unknown classes are errors, so typos in
the extractor's output get caught here instead of turning up as odd rows in the viewer.
"""

import json
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

FORMAT_VERSION = 1

# Same order as CLASS_ORDER in the viewer (prototype/app.js).
CLASSES = ("Active", "Discrete", "Passive", "Connector", "Electromechanical", "Other")


def _none_to_empty(v):
    return "" if v is None else v


def _bundle_path(v: str) -> str:
    parts = v.split("/")
    if v.startswith("/") or "\\" in v or any(p in ("", ".", "..") for p in parts):
        raise ValueError("must be a relative path inside the bundle, like previews/u1-sym.svg")
    return v


def _http_url(v):
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None
    if not v.lower().startswith(("http://", "https://")) or any(c.isspace() for c in v):
        raise ValueError("must be an http:// or https:// link")
    return v


Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,127}$")]
Text = Annotated[str, BeforeValidator(_none_to_empty), StringConstraints(strip_whitespace=True)]
Required = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
OptText = Annotated[str | None, BeforeValidator(lambda v: (v.strip() or None) if isinstance(v, str) else v)]
BundlePath = Annotated[str, AfterValidator(_bundle_path)]
Url = Annotated[str | None, AfterValidator(_http_url)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Project(Strict):
    id: Id
    name: Required
    repo: OptText = None
    path: OptText = None


class Usage(Strict):
    project: Id
    refs: Text = ""
    qty: PositiveInt  # per board


class DigiKey(Strict):
    pn: Required
    packaging: OptText = None
    stock: NonNegativeInt | None = None
    price_breaks: list[tuple[PositiveInt, NonNegativeFloat]] = []
    fetched_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _breaks_ascend(self):
        qtys = [q for q, _ in self.price_breaks]
        if any(b <= a for a, b in zip(qtys, qtys[1:])):
            raise ValueError("price_breaks quantities must go up, with no repeats, e.g. [[1, 3.03], [10, 2.20]]")
        return self


class Library(Strict):
    symbol: OptText = None     # where it comes from, e.g. "KiCad stock" or "Project-local (hardware/libraries)"
    footprint: OptText = None
    model3d: bool = False
    zip: BundlePath | None = None


class Previews(Strict):
    symbol: BundlePath | None = None
    footprint: BundlePath | None = None
    thumb: BundlePath | None = None


class Part(Strict):
    id: Id
    mpn: Required
    manufacturer: Text = ""
    class_: Literal[*CLASSES] = Field(alias="class")
    category: Required
    description: Text = ""
    symbol: Text = ""
    footprint: Text = ""
    datasheet: Url = None
    mozz_choice: bool = False
    notes: Text = ""
    library: Library = Library()
    previews: Previews = Previews()
    usage: list[Usage] = []
    digikey: DigiKey | None = None

    @model_validator(mode="after")
    def _one_usage_per_project(self):
        seen = set()
        for u in self.usage:
            if u.project in seen:
                raise ValueError(f"usage lists project {u.project!r} twice; put all its refs in one entry")
            seen.add(u.project)
        return self

    def file_refs(self):
        """(kind, bundle path) for every file this part points at."""
        refs = [("previews.symbol", self.previews.symbol), ("previews.footprint", self.previews.footprint),
                ("previews.thumb", self.previews.thumb), ("library.zip", self.library.zip)]
        return [(k, p) for k, p in refs if p]


class ImportFile(Strict):
    version: Literal[1] = FORMAT_VERSION
    sample: bool = False  # true while stock and prices are placeholders; the viewer shows a "Sample data" pill
    projects: list[Project] = []
    parts: list[Part] = []

    @model_validator(mode="after")
    def _unique_ids(self):
        for what, items in (("project", self.projects), ("part", self.parts)):
            seen = set()
            for item in items:
                if item.id in seen:
                    raise ValueError(f"{what} id {item.id!r} appears twice")
                seen.add(item.id)
        return self


class InvalidImport(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def parse_import(raw: bytes) -> ImportFile:
    """Validate recd.json. Raises InvalidImport with one readable line per problem."""
    try:
        loose = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise InvalidImport([f"recd.json isn't valid JSON: {e}"]) from None
    try:
        return ImportFile.model_validate_json(raw)
    except ValidationError as e:
        raise InvalidImport([_describe(err, loose) for err in e.errors()]) from None


def _describe(err, loose) -> str:
    loc = err["loc"]
    where = ""
    for item in loc:
        if isinstance(item, int):
            where += f"[{item}]"
        else:
            where += f".{item}" if where else str(item)
    # name the part or project, since an index alone is hard to find in a big file
    if len(loc) >= 2 and loc[0] in ("parts", "projects") and isinstance(loc[1], int):
        try:
            ident = loose[loc[0]][loc[1]].get("id") or loose[loc[0]][loc[1]].get("mpn")
        except (AttributeError, IndexError, KeyError, TypeError):
            ident = None
        if ident:
            where = f"{loc[0]}[{loc[1]}] ({ident})" + where[len(f"{loc[0]}[{loc[1]}]"):]
    msg = err["msg"].removeprefix("Value error, ")
    return f"{where or 'recd.json'}: {msg}"
