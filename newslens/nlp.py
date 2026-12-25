from __future__ import annotations

import functools
import re
from collections import Counter
from typing import Any

from textblob import TextBlob

from .ai_provider import AIProviderAdapter
from .config import MAX_ARTICLE_CHARS
from .extractor import clean_text, is_sensitive
from .trust import assess_trust_score

STOP_WORDS = set(
    "a an and are as at be been by can could did do for from had has have he her hers him his how i if in into is it "
    "its may might more most must my no not of on or our ours she should so than that the their theirs them then there "
    "these they this those to was we were what when where which who will with would you your about after all also any "
    "because before between both but during each even first get got had has have having here however into just like "
    "made make many more most much must new now off only other out over own said same see she should since some still "
    "such take than that their them then there these they this those through time too under until very want was way "
    "well were what when where which while who why will with within without would year years".split()
)

MULTILINGUAL_STOP_WORDS = STOP_WORDS | {
    # Spanish / Portuguese / Italian / French
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al", "en", "con", "por", "para", "sobre",
    "entre", "sin", "como", "más", "mas", "pero", "que", "qué", "quien", "cuando", "donde", "este", "esta", "estos",
    "estas", "ese", "esa", "esos", "esas", "su", "sus", "se", "ha", "han", "fue", "fueron", "son", "ser", "es", "está",
    "están", "desde", "hasta", "según", "hoy", "durante", "dos", "tres", "tras", "ante", "bajo", "muy", "también",
    "le", "les", "des", "du", "au", "aux", "et", "ou", "dans", "sur", "avec", "pour", "par", "pas", "plus", "qui",
    "est", "sont", "ont", "une", "ces", "cet", "cette", "il", "elle", "ils", "elles", "nous", "vous", "leur", "leurs",
    "os", "as", "um", "uma", "no", "na", "nos", "nas", "do", "da", "dos", "das", "ao", "aos", "em", "com", "pelo", "pela",
    "il", "lo", "gli", "di", "da", "che", "con", "non", "per", "una", "uno", "sono", "nel", "nella", "alle", "dalla",
    # German / Dutch
    "der", "die", "das", "ein", "eine", "einen", "einem", "einer", "und", "oder", "aber", "mit", "von", "zu", "zum",
    "zur", "im", "in", "am", "an", "auf", "für", "aus", "bei", "nach", "über", "unter", "vor", "durch", "als", "wie",
    "ist", "sind", "war", "waren", "hat", "haben", "wird", "werden", "nicht", "auch", "noch", "sich", "den", "dem",
    "het", "een", "van", "voor", "met", "zijn", "wordt", "door", "maar", "niet", "ook", "aan",
    # Hindi (Devanagari)
    "के", "का", "की", "को", "में", "से", "पर", "ने", "है", "हैं", "था", "थी", "थे", "और", "या", "एक", "यह", "वह",
    "इस", "उस", "जो", "कि", "कर", "करने", "किया", "गया", "गई", "हो", "नहीं", "भी", "तक", "लिए", "साथ", "दिया",
    # Arabic
    "في", "من", "على", "إلى", "عن", "مع", "أن", "إن", "التي", "الذي", "هذا", "هذه", "ذلك", "تلك", "هو", "هي", "هم",
    "كان", "كانت", "يكون", "بين", "بعد", "قبل", "قد", "لم", "لن", "لا", "ما", "أو", "ثم", "كما", "كل", "تم", "عند",
    # Russian
    "и", "в", "во", "на", "с", "со", "к", "по", "о", "об", "от", "до", "из", "за", "для", "не", "что", "как", "это",
    "он", "она", "они", "мы", "вы", "быть", "был", "была", "были", "есть", "при", "уже", "или", "но", "а", "то",
}

CLAIM_CUES = re.compile(
    r"(?:\b(?:according to|reported|announced|confirmed|found|shows|revealed|said|states|expects|will|plans to|caused|"
    r"resulted in|estimated|claimed|argued|warned|data shows|"
    r"según|informó|señaló|indicó|anunció|confirmó|afirmó|estimó|advirtió|"
    r"selon|annoncé|confirmé|indiqué|rapporté|estimé|averti|déclaré|"
    r"laut|berichtete|bestätigte|erklärte|kündigte|warnte|schätzt|"
    r"segundo|informou|anunciou|confirmou|afirmou|estimou|"
    r"secondo|annunciato|confermato|dichiarato|riferito|"
    r"сообщил|заявил|подтвердил|отметил|оценил|предупредил|по данным)\b|"
    r"अनुसार|बताया|कहा|घोषणा|पुष्टि|रिपोर्ट|अनुमान|चेतावनी|"
    r"وفقاً|وفقا|أفاد|أعلن|أكد|قال|أشار|تقدير|حذر|"
    r"表示|报道|宣布|确认|指出|估计|警告|によると|発表した|報告|確認|指摘)",
    re.I,
)

DATE_PATTERN = re.compile(
    r"(?:\b(?:\d{4}-\d{1,2}-\d{1,2}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|"
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|"
    r"janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre|"
    r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)"
    r"\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}\s+de\s+[a-záéíóúñ]+(?:\s+de\s+\d{4})?|\d{1,2}/\d{1,2}/\d{2,4})\b|"
    r"\d{4}年\d{1,2}月(?:\d{1,2}日)?)",
    re.I,
)

LANGUAGE_NAMES = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "hi": "Hindi",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "ar": "Arabic",
    "fa": "Persian",
    "ru": "Russian",
    "uk": "Ukrainian",
    "zh-cn": "Chinese (Simplified)",
    "zh-tw": "Chinese (Traditional)",
    "ja": "Japanese",
    "ko": "Korean",
    "nl": "Dutch",
    "sv": "Swedish",
    "no": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "tr": "Turkish",
    "pl": "Polish",
    "cs": "Czech",
    "hu": "Hungarian",
    "ro": "Romanian",
    "el": "Greek",
    "he": "Hebrew",
    "vi": "Vietnamese",
    "th": "Thai",
    "id": "Indonesian",
    "ms": "Malay",
    "sw": "Swahili",
    "ne": "Nepali",
    "si": "Sinhala",
    "af": "Afrikaans",
    "ca": "Catalan",
    "hr": "Croatian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "bg": "Bulgarian",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "et": "Estonian",
}

SUPPORTIVE_ROOTS = (
    "support", "praise", "welcome", "benefit", "success", "improve", "strong", "progress", "gain",
    "boost", "approv", "hail", "positive", "effective", "secure", "pledge", "enable", "opportunit",
    "celebrat", "clean",
)
CRITICAL_ROOTS = (
    "critic", "fail", "risk", "concern", "warn", "oppos", "cost", "delay", "backlash", "flaw",
    "harm", "reject", "problem", "controvers", "waste", "crisis", "declin", "threat", "accus",
    "protest", "doubt", "disrupt", "anger",
)
EMOTIONAL_ROOTS = (
    "shock", "outrage", "fear", "hope", "anger", "joy", "alarm", "devastat", "thrill", "fury",
    "panic", "proud", "worry", "disappoint", "concern", "welcome",
)

MULTILINGUAL_SUPPORTIVE = {
    # Spanish / Portuguese / French / German / Italian
    "récord", "histórico", "impulsó", "éxito", "beneficio", "beneficios", "mejora", "mejorar", "apoyo", "apoyar",
    "progreso", "crecimiento", "limpia", "limpio", "favorable", "positivo", "positiva", "avance", "avances",
    "elogió", "celebra", "aprobó", "fortalece", "oportunidad", "eficiente", "seguro", "solución",
    "succès", "progrès", "soutien", "soutenir", "amélioration", "positif", "positive", "croissance", "record",
    "bénéfice", "favorable", "renforcer", "propre", "efficace", "opportunité", "approuvé",
    "erfolg", "fortschritt", "unterstützung", "positiv", "wachstum", "rekord", "verbesserung", "vorteil", "sauber",
    "sucesso", "progresso", "apoio", "benefício", "crescimento", "melhoria", "positivo", "recorde",
    "successo", "progresso", "sostegno", "crescita", "positivo", "miglioramento", "vantaggio",
    # Hindi / Arabic / Russian / CJK / Japanese / Korean
    "सफलता", "प्रगति", "लाभ", "सुधार", "समर्थन", "बढ़ावा", "रिकॉर्ड", "मजबूत", "विकास", "स्वच्छ", "सकारात्मक",
    "نجاح", "تقدم", "دعم", "تحسن", "نمو", "إيجابي", "فوائد", "قياسي", "تعزيز", "نظيفة",
    "успех", "прогресс", "поддержка", "рост", "рекорд", "улучшение", "польза", "позитивный", "развитие",
    "成功", "进步", "支持", "增长", "改善", "积极", "利好", "突破", "创新", "繁荣",
    "成功", "進歩", "支持", "成長", "改善", "前向き", "記録", "拡大", "強化",
    "성공", "발전", "지원", "성장", "개선", "긍정", "확대", "강화",
}

MULTILINGUAL_CRITICAL = {
    # Spanish / Portuguese / French / German / Italian
    "crisis", "riesgo", "riesgos", "crítica", "críticas", "critican", "fracaso", "problema", "problemas", "retraso",
    "peligro", "advertencia", "advirtió", "daño", "rechazo", "protesta", "preocupación", "caída", "déficit", "amenaza",
    "risque", "crise", "critique", "échec", "problème", "retard", "danger", "avertissement", "rejet", "baisse", "menace",
    "krise", "risiko", "kritik", "scheitern", "problem", "verzögerung", "gefahr", "warnung", "schaden", "rückgang", "protest",
    "crise", "risco", "crítica", "fracasso", "problema", "atraso", "perigo", "alerta", "queda", "ameaça",
    "crisi", "rischio", "critica", "fallimento", "problema", "ritardo", "pericolo", "allarme", "calo", "minaccia",
    # Hindi / Arabic / Russian / CJK / Japanese / Korean
    "संकट", "जोखिम", "आलोचना", "विफल", "समस्या", "देरी", "नुकसान", "विरोध", "चिंता", "गिरावट", "खतरा", "चेतावनी",
    "أزمة", "خطر", "انتقاد", "فشل", "مشكلة", "تأخير", "ضرر", "احتجاج", "قلق", "تراجع", "تهديد", "تحذير",
    "кризис", "риск", "критика", "провал", "проблема", "задержка", "ущерб", "протест", "угроза", "падение", "опасность",
    "危机", "风险", "批评", "失败", "问题", "延迟", "损失", "抗议", "担忧", "下降", "威胁", "警告",
    "危機", "リスク", "批判", "失敗", "問題", "遅延", "懸念", "下落", "脅威", "警告",
    "위기", "위험", "비판", "실패", "문제", "지연", "우려", "하락", "위협", "경고",
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff]")


def _match_roots(tokens: list[str], roots: tuple[str, ...]) -> list[str]:
    return [tok for tok in tokens if any(tok.startswith(root) for root in roots)]


def split_sentences(text: str) -> list[str]:
    if re.search(r"[।。！？؟]", text):
        parts = re.split(r"(?<=[.!?।。！？؟])\s*|(?<=[\r\n])\s*", text)
        cleaned = [s.strip() for s in parts if s.strip()]
        if cleaned:
            return cleaned
    try:
        import nltk

        return [s.strip() for s in nltk.sent_tokenize(text) if s.strip()]
    except (ImportError, LookupError):
        return [s.strip() for s in re.split(r"(?<=[.!?।。！？؟])\s+", text) if s.strip()]


def words(text: str) -> list[str]:
    raw_tokens = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", text, re.UNICODE)
    out: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if _CJK_RE.search(low):
            chars = [ch for ch in low if _CJK_RE.match(ch)]
            if len(chars) >= 2:
                out.extend("".join(chars[i : i + 2]) for i in range(len(chars) - 1))
            elif chars:
                out.append(chars[0])
            continue
        is_ascii = all(ord(ch) < 128 for ch in low)
        min_len = 3 if is_ascii else 2
        if len(low) >= min_len and low not in MULTILINGUAL_STOP_WORDS:
            out.append(low)
    return out


def keyword_list(text: str, limit: int = 8) -> list[dict[str, Any]]:
    counts = Counter(words(text))
    return [{"word": word, "count": count} for word, count in counts.most_common(limit)]


def rank_sentences(sentences: list[str], word_counts: Counter[str], limit: int) -> list[tuple[int, str]]:
    if len(sentences) <= limit:
        return list(enumerate(sentences))
    ranked: list[tuple[float, int, str]] = []
    for index, sentence in enumerate(sentences):
        tokens = words(sentence)
        score = sum(word_counts[token] for token in tokens) / max(len(tokens), 1)
        if index == 0:
            score *= 1.25
        ranked.append((score, index, sentence))
    chosen = sorted(sorted(ranked, key=lambda r: (r[0], -r[1]), reverse=True)[:limit], key=lambda r: r[1])
    return [(idx, sent) for _, idx, sent in chosen]


def _detect_script_fallback(text: str) -> str:
    checks = [
        (r"[\u0900-\u097F]", "hi"),
        (r"[\u0B80-\u0BFF]", "ta"),
        (r"[\u0980-\u09FF]", "bn"),
        (r"[\u0C00-\u0C7F]", "te"),
        (r"[\u0D00-\u0D7F]", "ml"),
        (r"[\u0600-\u06FF]", "ar"),
        (r"[\u0400-\u04FF]", "ru"),
        (r"[\uAC00-\uD7AF]", "ko"),
        (r"[\u3040-\u30FF]", "ja"),
        (r"[\u4E00-\u9FFF]", "zh-cn"),
        (r"[\u0370-\u03FF]", "el"),
        (r"[\u0590-\u05FF]", "he"),
        (r"[\u0E00-\u0E7F]", "th"),
    ]
    for pattern, code in checks:
        if len(re.findall(pattern, text)) >= 4:
            return code
    return "unknown"


def detect_language(text: str) -> dict[str, Any]:
    try:
        from langdetect import LangDetectException, detect

        try:
            code = detect(text[:5000]).lower()
        except LangDetectException:
            code = _detect_script_fallback(text)
    except ImportError:
        code = _detect_script_fallback(text)

    if code == "unknown":
        return {
            "code": "unknown",
            "label": "Undetermined (multilingual fallback active)",
            "name": "Unknown",
            "supported_local": True,
        }
    name = LANGUAGE_NAMES.get(code, code.upper())
    return {
        "code": code,
        "label": f"{name} (auto-detected)",
        "name": name,
        "supported_local": True,
    }


def _count_syllables(word: str) -> int:
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 1
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", word)
    word = re.sub(r"^y", "", word)
    vowels = re.findall(r"[aeiouy]{1,2}", word)
    return max(1, len(vowels))


def estimate_reading_complexity(text: str, sentences: list[str], language_code: str) -> dict[str, Any]:
    if not sentences:
        return {
            "available": False,
            "label": "Unavailable",
            "avg_sentence_words": None,
            "flesch_ease": None,
            "message": "Not enough sentence structure to estimate reading complexity.",
        }

    if language_code in {"en", "unknown"}:
        word_tokens = re.findall(r"\b[A-Za-z]+\b", text)
        if word_tokens:
            syllables = sum(_count_syllables(w) for w in word_tokens)
            avg_words = len(word_tokens) / max(len(sentences), 1)
            avg_syllables = syllables / max(len(word_tokens), 1)
            flesch = round(206.835 - 1.015 * avg_words - 84.6 * avg_syllables, 1)
            if flesch >= 65:
                band = "Accessible / Plain"
            elif flesch >= 45:
                band = "Standard news"
            else:
                band = "Dense / Technical"
            return {
                "available": True,
                "label": band,
                "flesch_ease": flesch,
                "avg_sentence_words": round(avg_words, 1),
                "message": f"Estimated {band.lower()} (Flesch heuristic {flesch}, ~{round(avg_words, 1)} words/sentence).",
            }

    # Universal multilingual sentence-length & density estimate
    all_words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    is_cjk = bool(_CJK_RE.search(text))
    if is_cjk and len(all_words) <= len(sentences) * 3:
        avg_chars = len(re.sub(r"\s+", "", text)) / max(len(sentences), 1)
        band = "Accessible / Concise" if avg_chars <= 35 else ("Standard news" if avg_chars <= 65 else "Dense / Detailed")
        return {
            "available": True,
            "label": band,
            "flesch_ease": None,
            "avg_sentence_words": round(avg_chars, 1),
            "message": f"Universal readability estimate: {band.lower()} (~{round(avg_chars, 1)} chars/sentence; Flesch applies to English only).",
        }

    avg_words = len(all_words) / max(len(sentences), 1)
    band = "Accessible / Concise" if avg_words <= 14 else ("Standard news" if avg_words <= 24 else "Dense / Detailed")
    return {
        "available": True,
        "label": band,
        "flesch_ease": None,
        "avg_sentence_words": round(avg_words, 1),
        "message": f"Universal readability estimate: {band.lower()} (~{round(avg_words, 1)} words/sentence; Flesch applies to English only).",
    }


def classify_tone_local(
    sentences: list[str], language_code: str, language_name: str
) -> tuple[str, float, float | None, str, dict[str, Any], list[float]]:
    if language_code in {"en", "unknown"}:
        scores = [float(TextBlob(sentence).sentiment.polarity) for sentence in sentences]
        polarity = sum(scores) / max(len(scores), 1)
        if polarity > 0.12:
            label = "Supportive"
        elif polarity < -0.12:
            label = "Critical"
        else:
            label = "Neutral"

        all_tokens = [w.lower() for s in sentences for w in re.findall(r"[A-Za-z']+", s)]
        sup_words = list(dict.fromkeys(_match_roots(all_tokens, SUPPORTIVE_ROOTS)))[:18]
        cri_words = list(dict.fromkeys(_match_roots(all_tokens, CRITICAL_ROOTS)))[:18]
        emo_words = list(dict.fromkeys(_match_roots(all_tokens, EMOTIONAL_ROOTS)))[:18]

        sentence_labels: list[str] = []
        for sent, sc in zip(sentences, scores):
            s_toks = [w.lower() for w in re.findall(r"[A-Za-z']+", sent)]
            pos_hits = len(_match_roots(s_toks, SUPPORTIVE_ROOTS))
            neg_hits = len(_match_roots(s_toks, CRITICAL_ROOTS))
            if sc > 0.12 or (sc >= 0 and pos_hits > neg_hits):
                sentence_labels.append("Supportive")
            elif sc < -0.12 or (sc <= 0 and neg_hits > pos_hits):
                sentence_labels.append("Critical")
            else:
                sentence_labels.append("Neutral")

        scored_pairs = list(zip(sentences, scores))
        evidence = {
            "label": label,
            "polarity": round(polarity, 3),
            "explanation": (
                "TextBlob averages English word polarity across sentences alongside framing-signal word lists. "
                "This is a heuristic language signal—not a calibrated confidence score, political stance, bias check, or factual accuracy rating."
            ),
            "positive": [s for s, score in scored_pairs if score > 0.12][:4],
            "negative": [s for s, score in scored_pairs if score < -0.12][:4],
            "charged": [s for s, score in scored_pairs if abs(score) >= 0.45][:4],
            "sentence_signals": [
                {"sentence": s, "polarity": round(score, 2)} for s, score in scored_pairs if abs(score) >= 0.12
            ][:8],
            "sentence_labels": sentence_labels,
            "signal_words": {
                "supportive": sup_words,
                "critical": cri_words,
                "emotional": emo_words,
            },
        }
        return label, round(abs(polarity), 2), None, "textblob", evidence, scores

    # Multilingual local lexicon-based framing signal (avoids misapplying English TextBlob)
    scores = []
    sentence_labels = []
    sup_matched: list[str] = []
    cri_matched: list[str] = []

    for sent in sentences:
        low_sent = sent.lower()
        sent_tokens = re.findall(r"[^\W\d_]+", low_sent, re.UNICODE)
        pos_hits = [w for w in sent_tokens if w in MULTILINGUAL_SUPPORTIVE]
        neg_hits = [w for w in sent_tokens if w in MULTILINGUAL_CRITICAL]
        # Also catch CJK/substring lexicon terms in unspaced scripts
        if _CJK_RE.search(low_sent):
            pos_hits.extend(term for term in MULTILINGUAL_SUPPORTIVE if _CJK_RE.search(term) and term in low_sent)
            neg_hits.extend(term for term in MULTILINGUAL_CRITICAL if _CJK_RE.search(term) and term in low_sent)
        sup_matched.extend(pos_hits)
        cri_matched.extend(neg_hits)

        total_hits = len(pos_hits) + len(neg_hits)
        score = (len(pos_hits) - len(neg_hits)) / max(total_hits + 1, 2)
        scores.append(score)
        if len(pos_hits) > len(neg_hits):
            sentence_labels.append("Supportive")
        elif len(neg_hits) > len(pos_hits):
            sentence_labels.append("Critical")
        else:
            sentence_labels.append("Neutral")

    avg_score = sum(scores) / max(len(scores), 1)
    total_signals = len(sup_matched) + len(cri_matched)
    if total_signals == 0:
        label = "Neutral"
    elif avg_score > 0.12 or len(sup_matched) > len(cri_matched) + 1:
        label = "Supportive"
    elif avg_score < -0.12 or len(cri_matched) > len(sup_matched) + 1:
        label = "Critical"
    else:
        label = "Neutral"

    scored_pairs = list(zip(sentences, scores))
    evidence = {
        "label": label,
        "polarity": round(avg_score, 3),
        "explanation": (
            f"Multilingual lexical framing scan for {language_name}. Evaluates positive/critical signal terms without "
            "misapplying English-only TextBlob. Configure an AI provider for deeper semantic tone analysis."
        ),
        "positive": [s for s, sc in scored_pairs if sc > 0.12][:4],
        "negative": [s for s, sc in scored_pairs if sc < -0.12][:4],
        "charged": [s for s, sc in scored_pairs if abs(sc) >= 0.35][:4],
        "sentence_signals": [
            {"sentence": s, "polarity": round(sc, 2)} for s, sc in scored_pairs if abs(sc) >= 0.12
        ][:8],
        "sentence_labels": sentence_labels,
        "signal_words": {
            "supportive": list(dict.fromkeys(sup_matched))[:18],
            "critical": list(dict.fromkeys(cri_matched))[:18],
            "emotional": [],
        },
    }
    return label, round(abs(avg_score), 2), None, "multilingual-lexicon", evidence, scores


@functools.lru_cache(maxsize=2)
def _load_spacy(model_name: str):
    import spacy

    return spacy.load(model_name)


def extract_entities(text: str, spacy_model: str, language_code: str) -> dict[str, Any]:
    if language_code not in {"en", "unknown"}:
        return {
            "available": False,
            "people": [],
            "organizations": [],
            "locations": [],
            "message": "Local English spaCy NER was skipped for this language. Configure an AI provider for multilingual entity extraction.",
        }
    try:
        nlp = _load_spacy(spacy_model)
        doc = nlp(text[:MAX_ARTICLE_CHARS])
        groups: dict[str, list[str]] = {"people": [], "organizations": [], "locations": []}
        mapping = {"PERSON": "people", "ORG": "organizations", "GPE": "locations", "LOC": "locations", "FAC": "locations"}
        for entity in doc.ents:
            group = mapping.get(entity.label_)
            cleaned = entity.text.strip()
            if group and cleaned and cleaned not in groups[group]:
                groups[group].append(cleaned)
        return {
            "available": True,
            **groups,
            "message": f"Entities extracted using spaCy ({spacy_model}). Review names and categories.",
        }
    except (ImportError, OSError):
        return {
            "available": False,
            "people": [],
            "organizations": [],
            "locations": [],
            "message": "Named entity model unavailable. Install spaCy and en_core_web_sm (or configure an AI provider) to enable.",
        }


def build_highlights(
    sentences: list[str],
    key_indices: set[int],
    claims_set: set[str],
    scores: list[float],
    language_supported: bool,
) -> list[dict[str, Any]]:
    highlights: list[dict[str, Any]] = []
    for idx, sentence in enumerate(sentences[:140]):
        tags: list[str] = []
        if idx in key_indices:
            tags.append("key")
        cue_match = CLAIM_CUES.search(sentence)
        if sentence in claims_set or cue_match:
            tags.append("claim")
        score = scores[idx] if idx < len(scores) else 0.0
        if language_supported and abs(score) >= 0.28:
            tags.append("emotional")
            tags.append("positive" if score > 0 else "negative")
        highlights.append(
            {
                "index": idx,
                "text": sentence,
                "tags": tags,
                "polarity": round(score, 2) if language_supported else None,
                "claim_cue": cue_match.group(0) if cue_match else "",
            }
        )
    return highlights


def explain_sentence_local(
    sentence: str,
    context: str,
    tags: list[str],
    polarity: float | None = None,
    claim_cue: str = "",
) -> dict[str, str]:
    reasons: list[str] = []
    if "key" in tags:
        reasons.append("it contains high-frequency article terms used in the extractive summary")
    if "claim" in tags:
        cue_note = f" (matching attribution/claim cue '{claim_cue}')" if claim_cue else ""
        reasons.append(f"it includes reporting or claim-like phrasing{cue_note} that merits source verification")
    if "emotional" in tags and polarity is not None:
        direction = "positive" if polarity > 0 else "negative"
        reasons.append(f"lexical framing analysis scored its wording as {direction} (signal {polarity:+.2f})")
    if not reasons:
        reasons.append("it provides narrative context within the surrounding paragraph")
    return {
        "explanation": (
            f"This sentence was flagged because {' and '.join(reasons)}. "
            f"Surrounding context: \"{context[:260].strip()}...\""
            if len(context) > 260
            else f"This sentence was flagged because {' and '.join(reasons)}."
        ),
        "caveat": "Automated wording signals are not political bias checks or proof of factual accuracy.",
        "method": "Local heuristic inspection (no AI provider configured)",
    }


def assess_transparency(
    text: str,
    source_url: str,
    author: str = "",
    published_at: str = "",
    entities: dict[str, Any] | None = None,
) -> tuple[int, list[str]]:
    lower = text.lower()
    has_named_entity_people = bool((entities or {}).get("people"))
    checks = [
        (
            "Article includes a verifiable publication URL",
            bool(source_url),
            25,
        ),
        (
            "Named sources, officials, or attributed speakers appear",
            bool(CLAIM_CUES.search(text))
            or bool(re.search(r"\b(researchers|officials|spokesperson|investigadores|funcionarios|portavoz|ministerio|autoridades)\b", lower))
            or has_named_entity_people,
            25,
        ),
        (
            "Evidence, data, studies, or official records are referenced",
            bool(
                re.search(
                    r"(?:\b(?:study|report|data|survey|documents|records|research|evidence|filing|"
                    r"estudio|informe|datos|encuesta|documentos|investigación|evidencia|"
                    r"étude|rapport|données|enquête|recherche|studie|bericht|daten|untersuchung|"
                    r"estudo|relatório|dados|pesquisa|исследование|данные|отчёт)\b|"
                    r"अध्ययन|रिपोर्ट|डेटा|आंकड़े|दस्तावेज|शोध|تقرير|دراسة|بيانات|研究|报告|数据|調査|報告|研究|보고서)",
                    lower,
                )
            ),
            25,
        ),
        (
            "Author, byline, or publication date metadata is present",
            bool(author or published_at or DATE_PATTERN.search(text) or re.search(r"\b(author|byline|published|updated|publicado|publié)\b", lower)),
            25,
        ),
    ]
    score = sum(points for _, present, points in checks if present)
    details = [f"{'✓' if present else '○'} {label}" for label, present, _ in checks]
    return score, details


def analyze_text(
    text: str,
    title: str = "Article",
    source_url: str = "",
    author: str = "",
    published_at: str = "",
    spacy_model: str = "en_core_web_sm",
    ai_adapter: AIProviderAdapter | None = None,
    source_name: str = "",
    other_articles: list[dict[str, Any]] | None = None,
    evidence_links: list[dict[str, str]] | None = None,
    policy_links: list[dict[str, str]] | None = None,
    html_extracted: bool = False,
    publisher_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned = clean_text(text)[:MAX_ARTICLE_CHARS]
    sentences = split_sentences(cleaned)
    lang_info = detect_language(cleaned)
    lang_code = lang_info["code"]

    word_counts = Counter(words(cleaned))
    summary_pairs = rank_sentences(sentences, word_counts, limit=3)
    key_point_pairs = rank_sentences(sentences, word_counts, limit=5)

    summary = " ".join(s for _, s in summary_pairs)
    summary_method = "Extractive frequency summary (local heuristic)"
    key_points = [s for _, s in key_point_pairs]
    key_indices = {idx for idx, _ in key_point_pairs}

    tone, strength, confidence, tone_method, tone_evidence, sentence_scores = classify_tone_local(
        sentences, lang_code, lang_info["name"]
    )

    claims = [s for s in sentences if CLAIM_CUES.search(s)][:8]
    entities = extract_entities(cleaned, spacy_model, lang_code)

    ai_result = (
        ai_adapter.summarize_and_analyze(title, cleaned, lang_info["name"])
        if ai_adapter and ai_adapter.enabled
        else None
    )
    if ai_result:
        summary = str(ai_result.get("summary") or summary).strip()
        summary_method = f"AI-assisted summary ({ai_adapter.model})"
        if isinstance(ai_result.get("key_points"), list) and ai_result["key_points"]:
            key_points = [str(item).strip() for item in ai_result["key_points"][:5] if str(item).strip()]
        ai_tone = str(ai_result.get("tone", "")).strip()
        if ai_tone in {"Neutral", "Supportive", "Critical"}:
            tone = ai_tone
            tone_method = f"ai:{ai_adapter.model}"
            confidence = None
            tone_evidence["label"] = ai_tone
            if ai_result.get("tone_rationale"):
                tone_evidence["explanation"] = (
                    f"{ai_result['tone_rationale']} (AI language signal via {ai_adapter.model}; "
                    "not political stance, calibrated confidence, or factual accuracy.)"
                )
        ai_entities = ai_result.get("entities")
        if isinstance(ai_entities, dict) and not entities.get("available"):
            entities = {
                "available": True,
                "people": [str(x) for x in (ai_entities.get("people") or [])[:15]],
                "organizations": [str(x) for x in (ai_entities.get("organizations") or [])[:15]],
                "locations": [str(x) for x in (ai_entities.get("locations") or [])[:15]],
                "message": f"Entities extracted using {ai_adapter.model}. Review names and categories.",
            }
        if isinstance(ai_result.get("claims"), list) and ai_result["claims"]:
            ai_claims = [str(c).strip() for c in ai_result["claims"] if str(c).strip() and str(c).strip() in cleaned]
            if ai_claims:
                claims = ai_claims[:8]

    language_supported = True
    timeline = [
        {
            "date_text": DATE_PATTERN.search(sentence).group(),
            "evidence": sentence,
            "verified": False,
        }
        for sentence in sentences
        if DATE_PATTERN.search(sentence)
    ][:10]

    spaced_words = len(re.findall(r"[^\W\d_]+", cleaned, re.UNICODE))
    reading_minutes = (
        max(1, round(len(re.sub(r"\s+", "", cleaned)) / 450))
        if _CJK_RE.search(cleaned) and spaced_words <= len(sentences) * 3
        else max(1, round(spaced_words / 220))
    )
    complexity = estimate_reading_complexity(cleaned, sentences, lang_code)
    highlights = build_highlights(sentences, key_indices, set(claims), sentence_scores, language_supported)
    keywords = keyword_list(cleaned)

    trust_assessment = assess_trust_score(
        {
            "title": title,
            "article_text": cleaned,
            "source_url": source_url,
            "source_name": source_name,
            "author": author,
            "published_at": published_at,
            "claims": claims,
            "keywords": keywords,
            "entities": entities,
        },
        other_articles=other_articles,
        evidence_links=evidence_links,
        policy_links=policy_links,
        html_extracted=html_extracted,
        publisher_research=publisher_research,
    )
    tone_evidence["trust_inputs"] = {
        "evidence_links": list(evidence_links or []),
        "policy_links": list(policy_links or []),
        "html_extracted": bool(html_extracted),
        "publisher_research": publisher_research,
    }
    tone_evidence["trust_assessment"] = trust_assessment

    return {
        "text": cleaned,
        "summary": summary,
        "summary_method": summary_method,
        "key_points": key_points,
        "keywords": keywords,
        "entities": entities,
        "language": lang_info["label"],
        "language_code": lang_code,
        "language_supported": language_supported,
        "reading_minutes": reading_minutes,
        "reading_complexity": complexity,
        "tone": tone,
        "tone_strength": strength,
        "tone_confidence": confidence,
        "tone_method": tone_method,
        "tone_evidence": tone_evidence,
        "claims": claims,
        "timeline": timeline,
        "highlights": highlights,
        "trust_score": trust_assessment["score"],
        "trust_details": trust_assessment["trust_details"],
        "trust_assessment": trust_assessment,
        "sensitive_terms": is_sensitive(f"{title} {cleaned}"),
    }
