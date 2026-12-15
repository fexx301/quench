# Quench customer acquisition and break-even plan

**Pilot proposal · December 2026.** The first decision to test is whether replayable
evidence reduces the work of reviewing a Rust rewrite enough to justify a second job.
Quench supplied the archived inputs and operated the participants. No external sale
or endorsement is implied.

## First customers

Start with Rust consultancies already paid to migrate a C utility. A migration lead
owns the review budget and can compare Quench with their last manual review.
Ask maintainers of small open-source libraries for a separate usability cohort.
Keep these cohorts separate when reporting conversion.

Choose a public, licensed, deterministic bytes-in/bytes-out function with examples,
a named reviewer and a decision due this month. Defer projects requiring private
source, device I/O, global state or a multi-file build. Do not accept credentials,
personal data or a request to certify equivalence on every input.

## Funnel for one builder

All targets below are cumulative hypotheses from the first outreach date.
Limit free pilots to one function each and two active reviews at a time.

| Window | Work and channel | Decision |
|---|---|---|
| Days 1–30 | Identify 10 migration leads through existing developer contacts and 10 maintainers with public migration plans. Send individual invitations only where welcome. Aim for 5 replies and 3 scoped pilots. | Below 3 replies, interview two contacts about the offer before expanding outreach. |
| Days 31–60 | Run 3 pilots. Observe a reviewer using Studio, then deliver their approved trial separately. Ask for review time, decision and a follow-up function. | With fewer than 2 completed reviews, fix the blocking step before pricing experiments. |
| Days 61–90 | Request one referral per completed trial. Offer a written follow-up quote to each eligible commercial team. Target 2 repeat requests and 1 accepted quote. | Record declined prices. An accepted quote counts as intent until money actually settles. Revisit the offer if nobody returns. |

**Invitation draft**

> We're evaluating whether replayable test evidence saves time reviewing a C-to-Rust
> rewrite. Would you pick one small public function you already plan to migrate?
> I'll prepare a candidate and review report for free. You decide whether to use it.
> Could you spare 15 minutes to compare the evidence with your normal review?

The public pilot form at `/studio#pilot` prepares a local draft. The applicant may
open a GitHub issue for review and submit it themselves. Track each inquiry by
issue or agreed reference. Confirm licensing, public testnet publication, model
provider processing, example inputs and scope **before** running a job. Obtain
separate permission for testimonials. Supply the Rust candidate, original certificate
and [trial report](TRIAL.md). Ask for a decision after seven days. Stop after one
unanswered follow-up. Close declined requests without publishing private notes.

Track unique contacts → replies → qualified pilots → completed reviews → second
requests → paid customers. Record weekly counts by channel, acquisition hours,
cash expenses and the reason for each loss. Customer acquisition cost equals
outreach spend plus hours at the builder's stated hourly cost, divided by new
paying teams. Leave it undefined while that count is zero.

## Pricing and break-even

Proposed quotes per function are $5 Standard, $20 Parser and $50 High assurance.
See [scope and cost assumptions](PITCH.md) and [the fee experiment](fee-market.md).
The Studio calculator models successful v4 jobs in USD equivalents. It assumes
one translation, successful coverage and staking, no emissions, equal average
participation within each role and no bond income.

For price P and R rounds, the translator pool contributes 0.70 × P − $0.0005 per
job. Breakers collectively contribute 0.20 × P − $0.0033 × R / 20. Staking receives
the other 10%. Divide each group's monthly host bill by its per-job contribution
and round up. With 25 operators of each role at $7.09/month and a $5 job,
translators need 51 jobs and breakers need 178. The pooled floor is 79 before
gas, validator fees, support and labour. Enter those as extra cost per job.
At 10 jobs per team per month, 18 active teams would clear the breaker threshold.
That demand has not been demonstrated.

**Quench's own costs.** The v4 split leaves no platform margin. At zero retained
revenue no volume recovers positive company overhead. Test a separate, optional
integration service with consultancies. For example, $200 monthly fixed overhead
and $50 support revenue less $30 delivery cost per team would require 10 paying
teams before acquisition costs. These are illustrative assumptions. Before launch,
replace them with quotes, tracked labour and paid invoices, and include acquisition
cost amortized over observed retention. If contribution is zero or negative,
change the offer before increasing volume.
