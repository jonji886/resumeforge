# Deterministic Audit Rules

| Rule | Severity | Meaning |
|---|---|---|
| R01_DENIED_LEAKAGE | CRITICAL | User-denied fact reappears in the resume |
| R02_UNKNOWN_CONFIRMED | CRITICAL | UNKNOWN fact written as confirmed |
| R03_INVALID_REFERENCE | CRITICAL | Claim references an unknown fact version |
| R04_NUMBER_FABRICATION | HIGH | Number has no basis in original resume or facts |
| R05_ROLE_INFLATION | HIGH | Participation written as independent leadership |
| R06_SKILL_INFLATION | HIGH | Skill level exceeds supporting fact |
| R07_PHANTOM_PROJECT | HIGH | Project unsupported by facts |
| R09_TIME_CONFLICT | HIGH | Date range contradicts supporting facts |
| R10_DUPLICATE_CONTENT | MEDIUM | Repeated bullet or paragraph |
| R11_STRUCTURE | LOW | Missing recognizable sections (ATS risk) |

CRITICAL/HIGH findings block export. MEDIUM/LOW enter the repair flow.
