cd /tmp/bdata
for s in BTCUSDT ETHUSDT SOLUSDT XRPUSDT ADAUSDT DOGEUSDT SHIBUSDT PEPEUSDT LINKUSDT AVAXUSDT; do
 for y in 2020 2021 2022 2023 2024 2025 2026; do for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
  f=$s-1h-$y-$m.zip; [ -f $f ] && continue
  curl -sf -o $f "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/data/spot/monthly/klines/$s/1h/$f" || rm -f $f
 done; done
done
echo ALLDONE
