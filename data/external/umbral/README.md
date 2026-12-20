# Історія цін з Umbral Market

**Data by [Umbral Market](https://umbralmarket.com/forever).** Дані взяті з їхнього
безкоштовного публічного API за їхніми [умовами](https://umbralmarket.com/forever/developers#terms):
можна кешувати й обраховувати, з посиланням на джерело; не можна перепродувати
або публікувати як власний фід. Репозиторій приватний, для особистого аналізу.

Разовий імпорт (`collector/import_umbral.py`, запущено 20.12.2026), щоб заповнити період
до початку нашого власного збору (18.12.2026). Наші файли в `data/hourly/` не змінюються.

| Файл | Колонки | Що всередині |
|---|---|---|
| `daily_111.csv.gz` | `date,item_id,min,market,median,qty` | щодня, 5 880 предметів, 10.11–20.12.2026 |
| `hourly_111.csv.gz` | `ts_utc,item_id,min,market,median,qty` | щогодини, 300 найактивніших + 233 предмети з найбільшим оборотом (додано 20.12 з /history/{id}?period=7d), 13.12–20.12.2026 |
| `items_111.csv.gz` | `id,bkey,name,minp,mkt,med,qty,n,sold_per_day,sale_rate,avg_sale` | знімок /items 20.12: назви й оцінка продажів на добу |
| `raw/history_111.json.gz`, `houses_eu.json` | | сирі відповіді API |

Ціни в мідяках за одиницю (перевірено: `min` для Flask of Supreme Power 20.12 збігається
з нашим знімком, 180 989). `market` це їхня «ринкова» ціна, `min` найнижча, `median` медіана.
Повторний запуск: `python3 collector/import_umbral.py` (змінні `HOUSE`, `TOP_N`).
