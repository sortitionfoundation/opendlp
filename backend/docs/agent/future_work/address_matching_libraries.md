# Future work: an open source library for the address matcher

Raised while tuning the matcher for sc-1335 (2026-12-18). Nothing here has been
tried: the claims about the libraries are from their documentation and general
knowledge, not from running them on our data.

## The question

`src/opendlp/domain/address_matching.py` is written by hand and was tuned on
four past projects (three in the UK, one in Australia). Would an open source
address library parse more reliably, and be less tied to the projects we
happened to have?

## Short answer

**Probably not worth it for the UK and Australia. Worth a short experiment
before the first project in a country with a different way of writing
addresses.**

No library replaces the part of the matcher that carries the risk. See
[When to revisit](#when-to-revisit) for what would change that.

## What the matcher does, in two halves

See [The address check](../../address-check.md#the-matcher) for the rules.

| Half | Examples | Cost of getting it wrong | Could a library do it? |
| --- | --- | --- | --- |
| Accept more ways of writing the same address | abbreviations, `02` for `2`, the flat after the house, a county added at the end | a CHECK, so a person looks | Yes, and with wider coverage than our lists |
| Refuse to say OK for a different home | `FLAT E` is not `FLAT A`, a flat is not the house, `Elm Cottage` is not `Elms Cottage` | a wrong OK, which nobody sees | No. These are decisions about our problem, not parsing |

Our problem is also narrower than the one these libraries solve. We never have
to understand an address on its own. We compare what a respondent typed with the
handful of invited addresses at the same postcode.

## libpostal

[libpostal](https://github.com/openvenues/libpostal) with its Python binding
[pypostal](https://github.com/openvenues/pypostal). A C library with a
statistical model trained on OpenStreetMap and OpenAddresses.

What it offers:

- **Normalising**: `expand_address` turns `St` into `street` (and `saint`), in
  dozens of languages. This is its strongest part for us, and far wider than
  the `abbreviations` in `MatchRules`.
- **Parsing**: `parse_address` labels the parts: house number, road, unit,
  postcode, city.
- **Comparing**: the `dedupe` functions compare two addresses part by part and
  answer exact, likely, needs review or not a duplicate.

Why it does not replace the matcher:

- It parses and normalises. The rules that stop a wrong OK would still be ours,
  written against its output.
- Its dedupe functions were built for merging place records, where a wrong
  merge is cheap. For us a wrong OK is the expensive mistake.
- It is a model. When it labels a flat as a house number we cannot fix that
  with a rule, only work around it. UK flats and named houses are believed to
  be a weak spot, and they are our hard cases. This is the first thing an
  experiment should test.
- It is heavy: a compiled C library, about 2 GB of model data in the Docker
  image, and about that much memory in every web and Celery process that loads
  it.
- Upstream releases have been rare. Check how well it is maintained before
  relying on it.

## Other libraries

| Library | Fit |
| --- | --- |
| [uk_address_matcher](https://github.com/RobinL/uk_address_matcher) | Closest to our problem: messy UK addresses matched against a canonical list. UK only, and built on DuckDB for matching millions of records at once, not one respondent against a few candidates. |
| `usaddress`, `pyap` | Built for US (and Canadian) addresses. |
| `deepparse` | Neural parser for many countries. Brings in PyTorch. |
| Paid services (Loqate, Google Address Validation and others) | Respondents' addresses would leave our systems, which [Personal Data](../../personal-data.md) would have to allow. They also check against every address in a country, not against the addresses invited. |

## The cheaper answer to "is it tied to our data?"

A library does not answer that question. A hold-out test does.

Run the next project's reviewed spreadsheet through
`scripts/measure_address_matcher.py` **before** changing any rule, and record
the result. If the share sent to a person and the wrong OKs are close to the
four projects the rules were tuned on, the rules generalise. If not, that
project's rows say which half of the matcher is weak, and so whether a library
could help at all.

## If someone does the experiment

About half a day, all on a developer's machine. No address data leaves it.

1. Install libpostal and pypostal locally. Do not add them to `pyproject.toml`.
2. Swap libpostal in for the normalising step only (`expand_address` in place
   of our abbreviation list). Keep our decision rules.
3. Run the reviewed spreadsheets through the measure script, and repeat the
   exposure measure: the share of homes that would get OK against a different
   home at the same postcode.
4. Separately, run `parse_address` over invited addresses with flats and named
   houses, and count how often the flat and the house are labelled correctly.

Adopt it only if it sends clearly fewer respondents to a person **and** gives no
wrong OK on the known BAD rows **and** does not raise the exposure figure. With
the current rules about one respondent in eight goes to a person and the
exposure is about 0.5%, so there is not much room to gain in the UK.

## When to revisit

- A project in a country where our abbreviation and street-type lists do not
  apply, most of all one in another language. This is where libpostal's
  dictionaries are worth their weight.
- The hold-out test above shows many CHECK results caused by ways of writing an
  address that we do not recognise.
- The matcher's own lists start growing with every project. That is the sign
  we are rebuilding a library badly.

It is not a reason to revisit that a wrong OK turns up. That calls for a new
rule in the second half of the matcher, which no library supplies.
