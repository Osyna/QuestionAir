import re
from collections import Counter


class KeywordExtractor:
    def extract_keywords(self, text: str, num_keywords: int = 3):
        words = re.findall(r"[^\W\d_][^\W\d_-]{2,}", text.casefold(), re.UNICODE)
        stopwords = {
            "les",
            "des",
            "une",
            "dans",
            "pour",
            "avec",
            "sur",
            "par",
            "est",
            "sont",
            "que",
            "qui",
            "the",
            "and",
            "for",
            "with",
            "that",
            "this",
        }
        return [
            word
            for word, _ in Counter(
                word for word in words if word not in stopwords
            ).most_common(num_keywords)
        ]
