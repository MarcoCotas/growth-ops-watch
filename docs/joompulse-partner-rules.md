# JoomPulse partner programme: the rules the check uses

Source: https://br.joompulse.com/jp-programa-parceiros/ (public page, Portuguese)
Read on: 2026-12-17, around 10:35 UTC, in a browser (a plain HTTP request to the page returned 403).

The `partner_commissions` check uses only what is written here. The quotes below are copied word for word from the page text. Two edits, both marked: the page separates the two amounts of a range with an en dash (–), written here as a plain hyphen, and line breaks inside a card are joined with a space. The page also carries a testimonial from a partner about what they earned; it is one partner's account, not a rule, and the check does not use it. Nothing else on the page is about commissions, levels, coupons or payment dates.

If the page changes, update this file, the `levels` and `rules_read_on` in [config.toml](../config.toml), and rerun the tests.

## 1. Levels ("Sua Jornada de Prêmios")

The page shows nine cards. Transcribed in level order (the page lays them out in two rows, odd levels first):

| Level | Card text, word for word | Revenue (as written) | Rate (as written) |
|---|---|---|---|
| 1 | "NÍVEL 1 / Sem prêmio aqui, mas é o primeiro passo da sua jornada! / 20% de comissão" | not given | 20% |
| 2 | "NÍVEL 2 / Mochila da JoomPulse + Garrafa de Vinho / R$ 6.000 em receita gerada / 20% de comissão" | R$ 6.000 | 20% |
| 3 | "NÍVEL 3 / Alexa / R$ 6.000 - R$ 15.000 em receita gerada / 25% de comissão" | R$ 6.000 to R$ 15.000 | 25% |
| 4 | "NÍVEL 4 / Nespresso + Kit de Cápsulas / R$ 15.000 - R$ 40.000 em receita gerada / 30% de comissão" | R$ 15.000 to R$ 40.000 | 30% |
| 5 | "NÍVEL 5 / PlayStation 5 + FIFA / R$ 40.000 - R$ 100.000 em receita gerada / 35% de comissão" | R$ 40.000 to R$ 100.000 | 35% |
| 6 | "NÍVEL 6 / Último modelo do iPhone / R$ 100.000 - R$ 250.000 em receita gerada / 40% de comissão" | R$ 100.000 to R$ 250.000 | 40% |
| 7 | "NÍVEL 7 / Macbook / R$ 250.000 - R$ 500.000 em receita gerada / 45% de comissão" | R$ 250.000 to R$ 500.000 | 45% |
| 8 | "NÍVEL 8 / Viagem a Paris (passagens + hotel para 2 pessoas) / R$ 500.000 - R$ 1.000.000 em receita gerada / 50% de comissão" | R$ 500.000 to R$ 1.000.000 | 50% |
| 9 | "NÍVEL 9 / Fiat Pulse / + R$ 1.000.000 em receita gerada / 50% de comissão" | above R$ 1.000.000 | 50% |

("/" marks a line break on the card.)

## 2. Recurring commission

Word for word, from three places on the page:

- "Comissão recorrente em cada assinatura ativa. Você indica uma vez e recebe todo mês."
- "Enquanto o seu indicado for assinante da plataforma, o dinheiro continua entrando."
- "Comissão recorrente / Cada vendedor que você indica rende comissão enquanto ele for assinante. Você indica uma vez e a receita chega todo mês."

## 3. Coupons and the partner dashboard

Word for word, from "Como funciona", step "Acompanhe e receba":

- "Quem assinou com o seu cupom, quanto rendeu, quando cai, quanto falta para você subir de nível. Tudo transparente em um dashboard, sem ficar refém de intermediários."

From "Você nunca está sozinho": "E a comissão é sempre sua." From the top of the page: "O crédito é sempre seu."

## 4. Payment dates

The page gives none. "quando cai" (when it lands) says the dashboard shows the date, not what the date is. There is also no minimum payout, no rule on refunds or chargebacks, and no rule on what happens to the level if revenue falls.

## 5. Where the page is ambiguous, and the reading the check uses

The check flags money as wrong. So where the page allows two readings, it takes the one under which it would accuse less, or the most literal one, and says so. Each of these is an assumption to confirm with the partnerships team before the check pages anyone.

| # | What the page leaves open | Reading used | Why |
|---|---|---|---|
| A | What "receita gerada" (revenue generated) counts | What the partner's subscribers paid, added up since they joined (not per month, not the partner's own commission) | "Sua Jornada", "quanto falta para você subir de nível" and the ranges in the hundreds of thousands describe a running total. The dashboard lists "quanto rendeu" separately, which reads as the subscribers' payments. |
| B | Whether a level is reached at its lower bound or above it | At its lower bound: R$ 15.000,00 reaches level 4 | Level 2 is written as a single amount, "R$ 6.000 em receita gerada", which only makes sense as "reach R$ 6.000". |
| C | The ranges meet: level 3 ends at R$ 15.000 and level 4 starts there; levels 2 and 3 both start at R$ 6.000 | Revenue exactly on a bound accepts the rate of either side and never alerts. Money owed is computed at the lower rate. | The page supports both, so neither is an error. Computing what is owed at the lower rate means a "not paid" alert never claims more than the page guarantees. |
| D | Levels 1 and 2 both say 20%; levels 8 and 9 both say 50% | Taken as written: level 2 and level 9 add a prize, not a higher rate | That is what the cards say. A partner kept at level 1 after passing R$ 6.000 is still flagged, because they are owed 25% (level 3) and the level 2 prize. |
| E | From when a new rate applies | From the first full month after the revenue crossed the bound, to that whole month. Not to the month in which it was crossed, and not only to the revenue above the bound. | It is the lowest-paying reading the page allows, so an alert for a missed level is never an overstatement. |
| F | What "assinatura ativa" means for the month a customer cancels | A month's commission is owed when the subscriber was charged that month. A customer charged on 5 November who cancels on 3 December still earns the partner commission for November. A charge on or after the cancellation date does not happen, so a customer charged on 7 October who cancels on 5 November earns no November commission. | "enquanto ele for assinante": they were a subscriber for the month they paid. This is the literal reading, not the one that accuses least: "a subscriber for part of November" would owe the partner something for November. To confirm. |
| G | Coupons | One coupon belongs to one partner ("o seu cupom", "O crédito é sempre seu"). A coupon recorded for two partners is an error; until it is resolved, the commission on those subscriptions is not judged further, and their revenue still counts for the partner on the subscription row. | Paying both is paying twice; guessing which partner is right is not the watcher's call. |
| H | Payment date | Month M is paid by day 10 of month M+1 (`checks_from_day`). This is our assumption, not the page's. | The page gives no date. The setting moves with the real one. |
| I | Levels going down | Never. Revenue is a running total, so it only goes up. | Follows from A. |

## 6. What the sample data does not know

The subscription plans, prices, partner ids, coupons, customers and every amount in `data/` are invented. JoomPulse plan prices are not on this page and were not looked up. Only the level table, the rates and the rules above come from JoomPulse.
