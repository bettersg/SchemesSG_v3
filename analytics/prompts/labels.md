# Labelling prompts

Used by a Claude Code agent to label texts in `<data>/labels/todo/<task>_NNN.csv`
(columns `hash,text`). The agent writes `hash,label` rows to `<data>/labels/<task>.csv`
(append, never overwrite). Never copy query text into the repo, a commit, a PR, a chat
reply or any output other than that labels file.

Record the model name in `<data>/labels/<task>.meta` (one line).

## needs

What support does the person ask for? Pick 1 or 2 labels from the NCSS Programme
Taxonomy v1.1 needs list, joined with `|`, most important first. Use `Unclear` when
the text names no need (greetings, a scheme name only, gibberish). Use
`Scheme lookup` when the text only names a specific scheme or agency.

Caregiving support · Community participation/engagement · Counselling and crisis support ·
Education and learning · Work and employment · Financial and material support ·
Fostering and alternative care · Healthcare and well-being · Home maintenance ·
Housing and shelter support · Intrapersonal challenges · Retirement and legacy planning ·
Justice and legal protection · Family, parenting and relationships · Mental health ·
Disability support · Personal development · Recreational activities ·
Reintegration/Transition services · Social support · Substance and behavioural addictions recovery ·
Unclear · Scheme lookup

## chat_intent

The 2025 analysis labelled each chat's first follow-up into 3 buckets. Repeat it:

- `proper`: asks about the results or a scheme: eligibility, how to apply, contact,
  compare, more detail, narrowing the list.
- `search-like`: describes a new situation or need from scratch, as if typing into a
  search box, without referring to the results.
- `irrelevant`: unrelated to social support, tests, greetings, abuse.

## portal

Classify the request with the portal's own taxonomy (the same terms the catalogue uses,
grouped in `config/portal_taxonomy.csv`), so demand can be compared with supply and
profiles with scheme types. Write one label:

`type=<group>|<group>;who=<group>|<group>`

- `type`: 0 to 3 scheme-type groups the person asks for, most important first.
- `who`: 0 to 3 profile groups for the main beneficiary (not the person typing:
  "senior looking to help my son with special needs" is `Disability or special needs`).
- Leave a side empty when the text does not say (`type=Food support;who=`).
- Use `type=;who=` for greetings, scheme names only, gibberish.

Type groups: Active ageing · Addictions · Caregiver support · Chronic illness and palliative care ·
Community funding · Debt assistance · Disability support · Education · Employment ·
Ex-offender support · Family and parenting · Financial assistance · Food support · Healthcare ·
Housing and shelter · Legal aid · Mental health and counselling · Protection from violence ·
Retirement and financial planning · Technology · Transport · Youth development · Other

Who groups: Addictions · Adults or general public · Caregivers · Children (0-12) ·
Chronic or terminal illness · Disability or special needs · Ethnic community ·
Ex-offenders and families · Families and parents · Homeless · Low income ·
Mental health conditions · Migrant and domestic workers · Seniors ·
Unemployed or retrenched · Victims of abuse · Women · Youth and students

## unmet

These queries got weak matches. Name the theme in 2 to 5 words (for example
`dental costs for seniors`, `rental flat eviction`). Reuse an existing theme label from
the same file when it fits, so themes aggregate.

## agency_type

Classify each provider name once:

- `government`: ministry, statutory board, Town Council, CDC, government-run scheme.
- `non-government`: charity, VWO, social service agency, faith-based group, community
  group, social enterprise, foundation.
- `unknown`: cannot tell.

## Validation

For each task, the user hand-labels a random sample of 200 rows (needs and chat_intent),
stored as `<data>/labels/<task>.gold.csv` (`hash,label`). The dashboard reports agreement.
