# WoW Forever: архів цін аукціону

Щогодини GitHub Actions бере знімок аукціону з офіційного API Blizzard
(`dynamic-forever-eu`, `/data/wow/ruleset/{id}/auctions/{house}` і `/commodities`)
і зберігає по кожному товару: мінімальну ціну, 25-й процентиль, медіану (за одиницю, у мідяках),
кількість і число лотів.

## Налаштування (один раз)
1. develop.battle.net → API Access → Create Client. Redirect URL: `http://localhost`.
2. У репозиторії: Settings → Secrets and variables → Actions → New repository secret:
   `BLIZZARD_CLIENT_ID` і `BLIZZARD_CLIENT_SECRET`.
3. (Необов'язково) Settings → Variables → `HOUSES`, наприклад `111,117`.
   Аукціони: PvP 110/113/116, Normal 111/114/117, Hardcore 112/115/118,
   RP 119/120/121, RP PvP 123/124/125 (Альянс / Орда / Blackwater).
4. Actions → Collect auction prices → Run workflow, щоб перевірити перший запуск.

## Дані
- `data/hourly/<house>/YYYY/MM/DD/HH.csv.gz`: `item_id,min,p25,median,qty,auctions`
- `data/items.json`: назви товарів (заповнюються поступово, до 150 нових за запуск)
- `data/runs.csv`: журнал запусків
- `data/external/umbral/`: історія з 10.11.2026 від [Umbral Market](https://umbralmarket.com/forever) (Data by Umbral Market), див. README там

Розклад GitHub може запізнюватися на кілька хвилин, інколи пропускати годину.

## Списки купівлі для AuctionPlan

`collector/buy_plan.py buylists/<назва>.json` робить рядок плану `AP1P;...;#checksum` для аддона
AuctionPlan: лише купівля (запис `B`, стеля і кількість на предмет), без продажу. Стеля = P20
мінімальної ціни за 7 днів (налаштовується у файлі списку, можна ще `max_gold` на предмет).
Щогодини workflow оновлює `plans/<назва>.txt` (рядок для вставки) і `plans/<назва>.md` (таблиця).
Аддон перестає купувати за планом через 6 годин після його створення, тому бери свіжий.

### Довгі інвестиції (аддон 1.12.0+)

У списку купівлі предмет може мати `"hold"`: частини, які аддон не виставляє до дати й нижче цілі:
`"hold": [{"units": 6, "days": 14, "target_gold": 24}, {"units": 4, "after": "2027-01-06", "target_gold": 26}]`.
Уже наявне задає верхній рівень `"holding"` (див. опис у `collector/buy_plan.py`). Аддон пам'ятає
відкладене сам, тому наступні плани його не повторюють.
