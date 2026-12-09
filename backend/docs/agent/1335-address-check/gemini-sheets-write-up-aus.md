Done a quick exploration with Gemini in an "our working version" spreadsheet, to explore the formula. The write up (with made up address strings):

**Note:** This is for the Australian version of the check - where postcodes cover large areas.

## Overview of the Logic Leading to `address_check` (Column GR)

Here is a breakdown of how the `address_check` column (`Respondents!GR`) works, tracing its formula dependencies back to the raw data, followed by a Python script that reproduces the logic.

---

### 1\. Formula Dependency Chain (Working Back to Raw Data)

#### **Step 4 (Final Output): `Respondents!GR` (`address_check`)**

- **Formula (per row, e.g., `GR2`):**
  ```excel
  =if(row(GR2)=1, "address_check", if(countif('Aus Delivery Addresses'!H:H,GU2)>0, "ok", "check"))

  ```
- **What it does:** Checks whether the normalized street string in `Respondents!GU` (`strip street`) appears at least once in `'Aus Delivery Addresses'!H:H` (`strip street1`).
  - If found (`COUNTIF > 0`), it returns `"ok"`.
  - Otherwise, it returns `"check"`.
  - _(Note: `COUNTIF` in Google Sheets is **case-insensitive**, so `"42 wallaby"` matches `"42 WALLABY"`.)_

---

#### **Step 3a (Respondent Side): `Respondents!GU` (`strip street`)**

- **Formula (`GU1`):**
  ```excel
  =arrayformula(if(row(GU:GU)=1, "strip street", if(GQ:GQ="", "", trim(left(GQ:GQ, len(GQ:GQ)-len(regexextract(trim(GQ:GQ),"[^ ]+$")))))))

  ```
- **What it does:** Strips the last word (typically the street type, such as `St`, `Rd`, or `Way`) from `Respondents!GQ` (`primary_address1_copy`):
  1.  If `GQ` is blank, it returns `""`.
  2.  Otherwise, it trims `GQ` and extracts the final space-delimited word (`[^ ]+$`).
  3.  It subtracts that word's length from the length of `GQ`, takes that many characters from the left, and trims any trailing space.
  <!-- end list -->
  - _Made-up example:_ `"42 Wallaby Way"` $\\rightarrow$ `"42 Wallaby"`.

#### **Step 2a (Respondent Side): `Respondents!GQ` (`primary_address1_copy`)**

- **Formula (`GQ1`):**
  ```excel
  =ARRAYFORMULA(if(row(GQ1:GQ)=1,"primary_address1_copy",(AI1:AI)))

  ```
- **What it does:** Directly mirrors `Respondents!AI` (`primary_address1`).

#### **Step 1a (Raw Data): `Respondents!AI` (`primary_address1`)**

- **Raw data:** The respondent's street address line (e.g., `"42 Wallaby Way"` or `"Unit 5 12 Sample St"`).

---

#### **Step 3b (Reference Tab Side): `'Aus Delivery Addresses'!H` (`strip street1`)**

- **Formula (`H1`):**
  ```excel
  =ARRAYFORMULA(IF(ROW(H:H)=1, "strip street1", IF(B:B="", "", IFERROR(REGEXREPLACE(REGEXREPLACE(REGEXEXTRACT(B:B, "^([^,]+)"), "(?i)\s+(NORTH|SOUTH|EAST|WEST)$", ""), "\s+\S+$", ""), ""))))

  ```
- **What it does:** Normalizes the reference delivery address in `'Aus Delivery Addresses'!B` (`Property_Mail_Address5`) from the inside out:
  1.  If `B` is blank, returns `""`.
  2.  `REGEXEXTRACT(B:B, "^([^,]+)")`: Takes everything before the first comma (removing the suburb/locality).
      - _Made-up example:_ `"100 Example Rd North, Faketown"` $\\rightarrow$ `"100 Example Rd North"`.
  3.  `REGEXREPLACE(..., "(?i)\s+(NORTH|SOUTH|EAST|WEST)$", "")`: Case-insensitively removes a trailing compass direction (`NORTH`, `SOUTH`, `EAST`, or `WEST`) if present.
      - _Made-up example:_ `"100 Example Rd North"` $\\rightarrow$ `"100 Example Rd"`.
  4.  `REGEXREPLACE(..., "\s+\S+$", "")`: Removes the final space-delimited word (the street type).
      - _Made-up example:_ `"100 Example Rd"` $\\rightarrow$ `"100 Example"`.
  5.  `IFERROR(..., "")`: Falls back to `""` if the regex fails to match.

#### **Step 1b (Raw Data): `'Aus Delivery Addresses'!B` (`Property_Mail_Address5`)**

- **Raw data:** The full street and suburb string from the delivery addresses list (e.g., `"42 WALLABY WAY, SYDNEY"` or `"100 EXAMPLE RD NORTH, FAKETOWN"`).

---

### 2\. What It Is Doing as a Whole

As a whole, `address_check` (`GR`) is a **fuzzy-ish street-level validation check** against a master list of valid Australian delivery addresses (`'Aus Delivery Addresses'`).

Because people frequently abbreviate or vary street types (e.g., writing `"St"` vs `"Street"` vs `"Str"`, or `"Pl"` vs `"Place"`) and sometimes omit compass directions (`"North"`, `"South"`, etc.), comparing full address strings directly would cause false mismatches. To avoid this, the sheet:

1.  Strips the suburb, optional trailing compass direction, and street type from every valid address in `'Aus Delivery Addresses'`, leaving just the street number/unit and street name (e.g., `"42 WALLABY"`).
2.  Strips the street type from each respondent's `primary_address1` (e.g., `"42 Wallaby"`).
3.  Performs a case-insensitive exact match between the two stripped strings. If a match exists anywhere in the delivery addresses list, the respondent's address is marked `"ok"`; otherwise, it is flagged `"check"` for manual review.

---

### 3\. Python Script

The script below reproduces the exact spreadsheet logic. Because `GR` depends on both the `Respondents` tab and the `'Aus Delivery Addresses'` tab, the function accepts both lists of row dictionaries.

```python
import re
from typing import List, Dict, Optional


def strip_street_respondent(primary_address1: Optional[str]) -> str:
    """
    Replicates Respondents!GU ('strip street') from Respondents!GQ/AI ('primary_address1').
    Formula:
      if(GQ="", "", trim(left(GQ, len(GQ)-len(regexextract(trim(GQ),"[^ ]+$")))))
    """
    if not primary_address1:
        return ""

    trimmed = primary_address1.strip()
    if not trimmed:
        return ""

    match = re.search(r"[^ ]+$", trimmed)
    last_token_len = len(match.group(0)) if match else 0
    keep_len = max(0, len(primary_address1) - last_token_len)

    return primary_address1[:keep_len].strip()


def strip_street_aus_delivery(property_mail_address5: Optional[str]) -> str:
    """
    Replicates 'Aus Delivery Addresses'!H ('strip street1') from B ('Property_Mail_Address5').
    Formula:
      IF(B="", "", IFERROR(REGEXREPLACE(REGEXREPLACE(REGEXEXTRACT(B, "^([^,]+)"),
      "(?i)\\s+(NORTH|SOUTH|EAST|WEST)$", ""), "\\s+\\S+$", ""), ""))
    """
    if not property_mail_address5:
        return ""

    # 1. Extract everything before the first comma
    match = re.match(r"^([^,]+)", property_mail_address5)
    if not match:
        return ""
    street_part = match.group(1)

    # 2. Remove trailing compass direction (case-insensitive)
    street_part = re.sub(
        r"\s+(NORTH|SOUTH|EAST|WEST)$", "", street_part, flags=re.IGNORECASE
    )

    # 3. Remove trailing street type (last whitespace-delimited token)
    street_part = re.sub(r"\s+\S+$", "", street_part)

    return street_part


def compute_address_checks(
    respondents_rows: List[Dict[str, str]],
    aus_delivery_rows: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """
    Takes a list of dicts for Respondents (with key 'primary_address1') and
    'Aus Delivery Addresses' (with key 'Property_Mail_Address5').
    Returns a copy of respondents_rows with 'primary_address1_copy',
    'strip street', and 'address_check' populated.
    """
    # Build a case-insensitive lookup set of stripped delivery addresses
    valid_stripped_streets = {
        strip_street_aus_delivery(row.get("Property_Mail_Address5", "")).casefold()
        for row in aus_delivery_rows
    }

    results = []
    for row in respondents_rows:
        raw_addr = row.get("primary_address1") or ""
        stripped = strip_street_respondent(raw_addr)

        # COUNTIF in Google Sheets is case-insensitive
        status = "ok" if stripped.casefold() in valid_stripped_streets else "check"

        updated_row = dict(row)
        updated_row["primary_address1_copy"] = raw_addr
        updated_row["strip street"] = stripped
        updated_row["address_check"] = status
        results.append(updated_row)

    return results


# --- Example usage with made-up data ---
if __name__ == "__main__":
    sample_aus_delivery = [
        {"Property_Mail_Address5": "42 WALLABY WAY, SYDNEY"},
        {"Property_Mail_Address5": "100 EXAMPLE RD NORTH, FAKETOWN"},
        {"Property_Mail_Address5": "UNIT 5 12 SAMPLE ST, TESTVILLE"},
    ]

    sample_respondents = [
        {"primary_address1": "42 Wallaby Way"},       # -> "42 Wallaby" -> ok
        {"primary_address1": "100 Example Street"},   # -> "100 Example" -> ok
        {"primary_address1": "999 Unknown Ave"},      # -> "999 Unknown" -> check
    ]

    checked = compute_address_checks(sample_respondents, sample_aus_delivery)
    for r in checked:
        print(r["primary_address1"], "->", r["strip street"], "->", r["address_check"])

```
