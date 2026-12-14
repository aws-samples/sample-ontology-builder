//! Words of a text in Korean, Japanese and English at once, as the full-text index keeps
//! them. A record or a question mixes them ("AB-X100 모델이 몇 대", a knowledge
//! item's ko/en/ja forms): the text is cut into runs of one script and each run is cut by
//! its own segmenter — Hangul by Lindera with ko-dic, kana and kanji by Lindera with
//! IPADIC, anything else by ICU word breaks — with particles, endings and punctuation
//! left out. An identifier (letters and digits joined by '-', '_' or '.') is kept whole
//! beside its parts, so "AB-X100" is found as written. Every word is lowercased.
//!
//! Each Hangul run also gives its character pairs: ko-dic reads a name with its particle
//! as another word ("역세권이" -> 역세 / 권이, "전환율이" -> 전환 / 율이), so a
//! name and the same name with a particle shared no word; their pairs (역세, 세권) they do.

use std::collections::HashSet;
use std::sync::OnceLock;

use icu_segmenter::WordSegmenter;
use icu_segmenter::options::WordBreakInvariantOptions;
use lindera::dictionary::{DictionaryKind, load_embedded_dictionary};
use lindera::mode::Mode;
use lindera::segmenter::Segmenter;
use lindera::analysis::token_filter::BoxTokenFilter;
use lindera::analysis::token_filter::japanese_stop_tags::JapaneseStopTagsTokenFilter;
use lindera::analysis::token_filter::korean_stop_tags::KoreanStopTagsTokenFilter;
use lindera::analysis::tokenizer::Tokenizer;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Script {
    Hangul,
    Japanese,
    Other,
}

fn script(c: char) -> Script {
    match c as u32 {
        0xAC00..=0xD7A3 | 0x1100..=0x11FF | 0x3130..=0x318F | 0xA960..=0xA97F => Script::Hangul,
        0x3040..=0x309F | 0x30A0..=0x30FF | 0x31F0..=0x31FF | 0x3400..=0x4DBF
        | 0x4E00..=0x9FFF | 0xFF66..=0xFF9F => Script::Japanese,
        _ => Script::Other,
    }
}

// Korean tags left out: endings, particles and punctuation (ko-dic's tag set). Noun
// suffixes stay: a metric is named by them (재방문-율, 단말 수, 등록-률).
const KOREAN_STOP_TAGS: &[&str] = &[
    "EP", "EF", "EC", "ETN", "ETM", "IC", "JKS", "JKC", "JKG", "JKO", "JKB", "JKV", "JKQ",
    "JX", "JC", "SF", "SE", "SSO", "SSC", "SC", "SY",
];
// Japanese tags left out: particles, auxiliary verbs, symbols, fillers (IPADIC's).
const JAPANESE_STOP_TAGS: &[&str] = &[
    "助詞",
    "助詞,格助詞",
    "助詞,格助詞,一般",
    "助詞,格助詞,引用",
    "助詞,格助詞,連語",
    "助詞,係助詞",
    "助詞,副助詞",
    "助詞,間投助詞",
    "助詞,並立助詞",
    "助詞,終助詞",
    "助詞,副助詞／並立助詞／終助詞",
    "助詞,連体化",
    "助詞,副詞化",
    "助詞,特殊",
    "助動詞",
    "記号",
    "記号,一般",
    "記号,読点",
    "記号,句点",
    "記号,空白",
    "記号,括弧開",
    "記号,括弧閉",
    "フィラー",
];

fn tokenizer(kind: DictionaryKind) -> Tokenizer {
    let korean = matches!(kind, DictionaryKind::KoDic);
    let dictionary = load_embedded_dictionary(kind).expect("embedded dictionary");
    let mut tokenizer = Tokenizer::new(Segmenter::new(Mode::Normal, dictionary, None));
    let filter = match korean {
        true => BoxTokenFilter::from(KoreanStopTagsTokenFilter::new(
            KOREAN_STOP_TAGS.iter().map(|s| s.to_string()).collect(),
        )),
        _ => BoxTokenFilter::from(JapaneseStopTagsTokenFilter::new(
            JAPANESE_STOP_TAGS.iter().map(|s| s.to_string()).collect(),
        )),
    };
    tokenizer.append_token_filter(filter);
    tokenizer
}

fn korean() -> &'static Tokenizer {
    static T: OnceLock<Tokenizer> = OnceLock::new();
    T.get_or_init(|| tokenizer(DictionaryKind::KoDic))
}

fn japanese() -> &'static Tokenizer {
    static T: OnceLock<Tokenizer> = OnceLock::new();
    T.get_or_init(|| tokenizer(DictionaryKind::IPADIC))
}

// Particles a Korean word may end with, the longer first: a word is also kept without one
// ("수가" -> 수, "역세권이" -> 역세권), when the dictionary reads its last part as a
// particle (a J tag, or an entry joined with one: 권이/NNG+JKS). Only then: a noun ending
// in the same letter is a noun (원가, 효과, 회의, 단가: not cut to 원, 효...).
const PARTICLES: &[&str] = &[
    "에서는", "으로는", "이랑", "에서", "으로", "까지", "부터", "보다", "처럼", "마다", "에게", "한테",
    "이", "가", "은", "는", "을", "를", "의", "에", "로", "와", "과", "도", "만", "랑",
];

/// Korean as the dictionary reads it, every part kept (no stop tags): what tells a
/// particle at a word's end from a noun's last letter.
fn korean_parts() -> &'static Tokenizer {
    static T: OnceLock<Tokenizer> = OnceLock::new();
    T.get_or_init(|| {
        let dictionary = load_embedded_dictionary(DictionaryKind::KoDic).expect("embedded dictionary");
        Tokenizer::new(Segmenter::new(Mode::Normal, dictionary, None))
    })
}

/// The byte ends of the text's parts the dictionary reads as a particle (a J tag, or an
/// entry joined with one), read in the text's own context ("단말 수가": 수, 가/JKS).
fn particle_ends(text: &str) -> HashSet<usize> {
    let mut ends = HashSet::new();
    if let Ok(mut tokens) = korean_parts().tokenize(text) {
        for token in tokens.iter_mut() {
            let tag = token.details().first().map(|t| t.to_string()).unwrap_or_default();
            if tag.rsplit('+').next().is_some_and(|part| part.starts_with('J')) {
                ends.insert(token.byte_end);
            }
        }
    }
    ends
}

/// A Hangul run's words without a particle, and their character pairs (a lone character:
/// itself), as the knowledge's own BM25 cuts Hangul (core/query/linking.py tokens). `from`:
/// where the run starts in the text `particles` were read in.
fn pairs(run: &str, from: usize, particles: &HashSet<usize>, out: &mut Vec<String>) {
    let mut at = 0;
    for raw in run.split_whitespace() {
        let start = at + run[at..].find(raw).unwrap_or(0);
        at = start + raw.len();
        let word: String = raw.chars().filter(|c| script(*c) == Script::Hangul).collect();
        if word.is_empty() {
            continue;
        }
        let end = from + start + raw.trim_end_matches(|c: char| script(c) != Script::Hangul).len();
        let bare = match particles.contains(&end) {
            true => PARTICLES
                .iter()
                .find_map(|p| word.strip_suffix(p).filter(|rest| !rest.is_empty()))
                .unwrap_or(&word),
            false => &word,
        };
        if bare != word {
            out.push(bare.to_string());
        }
        let chars: Vec<char> = bare.chars().collect();
        match chars.len() {
            1 => out.push(chars[0].to_string()),
            _ => out.extend(chars.windows(2).map(|w| w.iter().collect::<String>())),
        }
    }
}

fn lindera(tokenizer: &Tokenizer, run: &str, out: &mut Vec<String>) {
    if let Ok(tokens) = tokenizer.tokenize(run) {
        for token in tokens {
            let word = token.surface.as_ref().trim();
            if word.chars().any(char::is_alphanumeric) {
                out.push(word.to_lowercase());
            }
        }
    }
}

fn icu(run: &str, out: &mut Vec<String>) {
    let segmenter = WordSegmenter::new_auto(WordBreakInvariantOptions::default());
    let breaks: Vec<usize> = segmenter.segment_str(run).collect();
    for pair in breaks.windows(2) {
        let word = &run[pair[0]..pair[1]];
        if word.chars().any(char::is_alphanumeric) {
            out.push(word.to_lowercase());
        }
    }
}

/// Letters and digits joined by '-', '_' or '.', at least one joiner: kept whole.
fn identifiers(text: &str, out: &mut Vec<String>) {
    for raw in text.split(|c: char| !(c.is_ascii_alphanumeric() || "-_.".contains(c))) {
        let word = raw.trim_matches(|c: char| "-_.".contains(c));
        if word.len() > 2 && word.contains(['-', '_', '.']) && word.chars().any(|c| c.is_ascii_alphanumeric()) {
            out.push(word.to_lowercase());
        }
    }
}

/// The text's words, in order, each lowercased; repeated words are kept (BM25 counts them).
pub fn words(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    // Particles read in the whole text's context: a word alone reads otherwise ("수가").
    let particles = match text.chars().any(|c| script(c) == Script::Hangul) {
        true => particle_ends(text),
        false => HashSet::new(),
    };
    let mut start = 0;
    let mut current: Option<Script> = None;
    let flush = |from: usize, to: usize, kind: Option<Script>, out: &mut Vec<String>| {
        let run = &text[from..to];
        match kind {
            Some(Script::Hangul) => {
                // A word's own words once each, its parts and its pairs together: a word the
                // dictionary keeps whole is its own pair too ("원가": not twice).
                let mut said = Vec::new();
                lindera(korean(), run, &mut said);
                pairs(run, from, &particles, &mut said);
                let mut seen = HashSet::new();
                out.extend(said.into_iter().filter(|w| seen.insert(w.clone())));
            }
            Some(Script::Japanese) => lindera(japanese(), run, out),
            _ => icu(run, out),
        }
    };
    for (at, c) in text.char_indices() {
        let kind = script(c);
        if current != Some(kind) {
            if let Some(previous) = current {
                flush(start, at, Some(previous), &mut out);
            }
            start = at;
            current = Some(kind);
        }
    }
    if current.is_some() {
        flush(start, text.len(), current, &mut out);
    }
    identifiers(text, &mut out);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn korean_particles_are_left_out_and_nouns_kept() {
        let found = words("재방문율을 지난주와 비교해 줘");
        assert!(found.contains(&"방문".to_string()) && found.contains(&"율".to_string()), "{found:?}");
        assert!(!found.contains(&"을".to_string()) && !found.contains(&"와".to_string()), "{found:?}");
    }

    #[test]
    fn a_mixed_question_keeps_each_language_and_the_identifier_whole() {
        let found = words("NX-A123B 모델이 JME에 몇 대 등록돼 있어?");
        assert!(found.contains(&"nx-a123b".to_string()), "{found:?}");
        assert!(found.contains(&"jme".to_string()), "{found:?}");
        assert!(found.contains(&"모델".to_string()), "{found:?}");
    }

    #[test]
    fn japanese_and_english_are_cut_by_their_own_segmenters() {
        let found = words("東京の再訪問率 return visit rate");
        assert!(found.contains(&"東京".to_string()), "{found:?}");
        assert!(found.contains(&"return".to_string()) && found.contains(&"rate".to_string()), "{found:?}");
        assert!(!found.contains(&"の".to_string()), "{found:?}");
    }

    #[test]
    fn a_noun_ending_in_a_particle_s_letter_is_kept_whole() {
        for noun in ["원가", "평가", "빈도", "효과", "회의", "단가"] {
            let found = words(noun);
            let last: String = noun.chars().last().unwrap().to_string();
            let first: String = noun.chars().next().unwrap().to_string();
            assert!(found.contains(&noun.to_string()), "{noun}: {found:?}");
            assert!(
                !found.contains(&first) || found.contains(&last),
                "{noun}: {found:?}"
            );
        }
    }

    #[test]
    fn a_word_s_pairs_are_said_once() {
        let found = words("역세권이 좋은");
        let counted = found.iter().filter(|w| w.as_str() == "역세").count();
        assert!(counted <= 2, "{found:?}");
    }

    #[test]
    fn a_name_and_the_name_with_a_particle_share_words() {
        for (name, asked) in [("역세권", "역세권이 좋은 곳"), ("전환율", "전환율이 얼마야"), ("단말 수", "단말 수가 몇")] {
            let stored: std::collections::HashSet<String> = words(name).into_iter().collect();
            let question: std::collections::HashSet<String> = words(asked).into_iter().collect();
            let shared: Vec<_> = stored.intersection(&question).collect();
            assert!(shared.len() >= stored.len().min(2), "{name} / {asked}: {shared:?}");
        }
    }
}

