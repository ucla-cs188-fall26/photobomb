import re
from dataclasses import dataclass
from pathlib import Path


MAX_PROMPT_LENGTH = 600
DEFAULT_SHORTLIST_COUNT = 15

PHOTO_CRITERIA = re.compile(
    r"\b(?:(?P<negated>not|no|avoid|without)\s+(?:any\s+|too\s+)?)?"
    r"(?:(?P<bright>bright(?:er|est)?|airy|well[ -]lit)|"
    r"(?P<dark>dark(?:er|est)?|moody|dim|low[ -]light)|"
    r"(?P<sharp>sharp(?:er|est)?|crisp|clear(?:er|est)?|in[ -]focus)|"
    r"(?P<soft>soft(?:er|est)?|dreamy|blurry|blurred|out[ -]of[ -]focus))\b"
)
DISTINCT_CRITERION = re.compile(
    r"\b(?:unique|varied|variety|distinct|(?:no|avoid|without|fewer)\s+(?:any\s+)?(?:near[ -])?duplicates?)\b"
)
OPPOSITES = {"bright": "dark", "dark": "bright", "sharp": "soft", "soft": "sharp"}
LABELS = {"bright": "Brighter photos", "dark": "Darker photos", "sharp": "Sharper photos", "soft": "Softer photos"}


def words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


@dataclass(frozen=True)
class PhotoPrompt:
    criteria: tuple[str, ...] = ()
    filename_phrases: tuple[str, ...] = ()
    distinct: bool = False

    def labels(self):
        labels = [LABELS[criterion] for criterion in self.criteria]
        if self.distinct:
            labels.append("One photo per duplicate group")
        return labels + [f'Filename contains "{phrase}"' for phrase in self.filename_phrases]

    def matches(self, filename):
        title = f" {words(Path(filename).stem)} "
        return all(f" {phrase} " in title for phrase in self.filename_phrases)

    def score(self, metrics):
        luma = metrics["mean_luma"]
        variance = metrics["lap_var_p90"]
        sharpness = variance / (variance + 400)
        values = {"bright": luma, "dark": 1 - luma, "sharp": sharpness, "soft": 1 - sharpness}
        return sum(values[criterion] for criterion in self.criteria)


def parse_prompt(text):
    if not text.strip():
        return PhotoPrompt()

    normalized = text.casefold().replace("“", '"').replace("”", '"')
    filename_pattern = r'\b(?:named|titled|filename(?:\s+contains)?)\s*:?\s*"([^"]+)"'
    filename_terms = re.findall(filename_pattern, normalized)
    if exact := re.fullmatch(r'"([^"]+)"[.!]?', normalized.strip()):
        filename_terms.append(exact[1])
    phrases = tuple(dict.fromkeys(filter(None, map(words, filename_terms))))
    description = re.sub(filename_pattern, "", normalized)
    if exact:
        description = ""
    criteria = []
    for match in PHOTO_CRITERIA.finditer(description):
        criterion = match.lastgroup
        if match["negated"]:
            criterion = OPPOSITES[criterion]
        if criterion not in criteria:
            criteria.append(criterion)
    distinct = bool(DISTINCT_CRITERION.search(description))
    return PhotoPrompt(tuple(item for item in criteria if OPPOSITES[item] not in criteria), phrases, distinct)
