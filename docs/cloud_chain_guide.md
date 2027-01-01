# راهنمای تست مسیر فارم → سرور ابری → استخر (Ubuntu 24.04)

این راهنما سه کار را پوشش می‌دهد:
1. آماده‌سازی سرور ابری Ubuntu 24.04
2. تست مسیر فارم تا سرور با `chain_echo_server.py` و `chain_echo_client.py`
3. تست مسیر سرور تا استخرها با `multi_pool_probe.py`

---

## ۱. آماده‌سازی سرور (Ubuntu 24.04)

وارد سرور شوید:

```bash
ssh ubuntu@IP_SERVER
```

(نام کاربری ممکن است `root` یا `ubuntu` باشد، بسته به ارائه‌دهنده.)

بسته‌های لازم را نصب کنید:

```bash
sudo apt update && sudo apt install -y python3 iputils-ping mtr-tiny git
python3 --version
```

ریپوی خودتان را دریافت کنید (فایل‌های جدید را قبلاً در ریپو commit کنید):

```bash
cd ~
git clone https://github.com/YOUR_GITHUB_USER/pool_network_tester.git
cd pool_network_tester
```

بررسی ping:

```bash
ping -c 3 8.8.8.8
```

> **توجه به قوانین ارائه‌دهنده:** بیشتر ارائه‌دهندگان ابری استخراج ارز را در شرایط استفاده‌شان ممنوع کرده‌اند. این ابزار هش نمی‌زند و فقط اتصال را می‌سنجد، اما قبل از شروع قوانین ارائه‌دهنده‌ی خودتان را بخوانید و از حساب کاربری غیر از ورکر تست استفاده کنید.

---

## ۲. تست مسیر فارم تا سرور

### الف) تست loopback روی خود سرور (برای اطمینان از درستی فایل‌ها)

یک ترمینال دیگر را در سرور باز کنید و سرور echo را اجرا کنید:

```bash
cd ~/pool_network_tester
python3 chain_echo_server.py --port 9000 --allow 127.0.0.1
```

در ترمینال اول، کلاینت را روی همان سرور اجرا کنید:

```bash
python3 chain_echo_client.py 127.0.0.1 9000 --minutes 0.5
```

باید `loss_pct` نزدیک صفر و `verdict` مثبت باشد.

### ب) باز کردن پورت برای IP فارم

IP عمومی فارم را پیدا کنید (روی هر دستگاه داخل فارم):

```bash
curl -s https://api.ipify.org; echo
```

روی سرور، فقط IP فارم را به پورت ۹۰۰۰ راه دهید:

```bash
sudo ufw allow OpenSSH
sudo ufw allow from IP_FARM to any port 9000 proto tcp
sudo ufw --force enable
sudo ufw status
```

> **مهم:** قبل از فعال کردن ufw حتماً `OpenSSH` را اجازه دهید، وگرنه از سرور بیرون می‌مانید. اگر ارائه‌دهنده فایروال جداگانه (Security Group) دارد، همان‌جا هم پورت ۹۰۰۰ را برای IP فارم باز کنید.

### پ) اجرای سرور echo

```bash
cd ~/pool_network_tester
python3 chain_echo_server.py --port 9000 --allow IP_FARM
```

### ت) اجرای کلاینت روی فارم

روی یک PC یا Linux داخل فارم (نیازی به نصب اضافه نیست):

```bash
python3 chain_echo_client.py IP_SERVER 9000 --minutes 10 --out farm_to_server.json
```

این تست را در ساعت‌های مختلف تکرار کنید. هر اجرا یک خلاصه‌ی JSON می‌دهد.

### اجرای دائمی سرور echo (اختیاری)

برای اجرای خودکار بعد از ریستارت سرور:

```bash
sudo tee /etc/systemd/system/chain-echo.service >/dev/null <<'EOF'
[Unit]
Description=Farm to server echo test
After=network-online.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/pool_network_tester
ExecStart=/usr/bin/python3 chain_echo_server.py --port 9000 --allow IP_FARM
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now chain-echo
sudo systemctl status chain-echo --no-pager
```

(اگر نام کاربری شما `ubuntu` نیست، مسیر و `User` را تغییر دهید. `IP_FARM` را هم با IP واقعی جایگزین کنید.)

---

## ۳. تست مسیر سرور تا استخرها

### الف) فایل استخرها

```bash
cd ~/pool_network_tester
cp pools.example.txt pools.txt
nano pools.txt
```

در `pools.txt` ورکر و رمز واقعی را بگذارید و استخرهای مورد نظر را اضافه کنید. فرمت هر خط:

```text
برچسب | آدرس | ورکر | رمز
```

سه شکل آدرس پشتیبانی می‌شود: `btc.viabtc.top:3333`، `stratum+tcp://btc.viabtc.top:3333` و `stratum+ssl://HOST:PORT`.

### ب) اجرا

```bash
python3 multi_pool_probe.py pools.txt --minutes 3 --ping-count 30
```

با `--mtr` گزارش مسیر (route) هم ذخیره می‌شود:

```bash
python3 multi_pool_probe.py pools.txt --minutes 5 --mtr
```

نتایج در پوشه‌ی `reports/` ساخته می‌شوند:
- `pools-YYYYMMDD-HHMMSS.csv` برای مقایسه‌ی استخرها در Excel یا Google Sheets
- `pools-YYYYMMDD-HHMMSS.json` شامل همه‌ی جزئیات، ping و mtr

> **هزینه‌ی زمان:** هر استخر تقریباً مدت `--minutes` طول می‌کشد. با ۵ استخر و ۳ دقیقه، حدود ۱۵ دقیقه زمان لازم است.

---

## ۴. خواندن نتایج و برآورد کل مسیر

مسیر کامل را این‌طور تقسیم کنید:

| بخش | منبع داده | کاربرد |
|---|---|---|
| فارم تا سرور | `farm_to_server.json` (`rtt_ms`, `loss_pct`, `jitter_ms`) | آیا فارم به سرور پایدار است؟ |
| سرور تا استخر | CSV (`tcp_avg_ms`, `fail_pct`, `drops`, `ping_avg_ms`) | آیا سرور به استخر پایدار است؟ |
| برآورد کل | جمع تقریبی تأخیرها | `RTT_کل ≈ RTT_فارم_به_سرور + RTT_سرور_به_استخر` |

**نکته‌ی stale:** با پروکسی، یک شیر دو مسیر را طی می‌کند. تأخیر یک‌طرفه تقریباً `RTT_کل / 2` است. اگر این مقدار از فاصله‌ی job استخر خیلی کوچک‌تر باشد، ریسک stale پایین است.

**نکته‌ی بازارسال و افت:** اگر `loss_pct` در بخش فارم تا سرور بالاتر از ۱٪ باشد، پروکسی نمی‌تواند مشکل را حل کند، چون بخش اول خودش ناپایدار است.

**نکته‌ی زمان:** برای مقایسه‌ی منصفانه، همه‌ی تست‌ها را در یک بازه‌ی زمانی و با مدت یکسان اجرا کنید.

---

## ۵. عیب‌یابی

| مشکل | راه‌حل |
|---|---|
| `connect failed` در کلاینت | فایروال یا Security Group پورت را نمی‌بندد. IP فارم در `--allow` درست باشد. |
| `refused` در لاگ سرور | IP فارم تغییر کرده. IP جدید را بررسی و `--allow` را به‌روز کنید. |
| `mtr` خطا می‌دهد | `sudo apt install -y mtr-tiny` یا بدون `--mtr` اجرا کنید. |
| `ping` بی‌پاسخ | برخی ارائه‌دهندگان ICMP را مسدود می‌کنند. در این حالت فقط اعداد TCP و تستر را ملاک قرار دهید. |
| ورکر را رد می‌کند | ورکر و رمز را در `pools.txt` بررسی کنید. |
| فایل `pools.txt` در گیت است | آن را از ریپو حذف کنید و در `.gitignore` بگذارید. |

---

## ۶. امنیت

- `pools.txt` و پوشه‌ی `reports/` شامل ورکر و IP هستند. آن‌ها را در `.gitignore` قرار دهید.
- echo server را بدون `--allow` اجرا نکنید.
- اگر سرور را به ابزار دیگری متصل می‌کنید، پورت ۹۰۰۰ را بعد از تست ببندید: `sudo ufw delete allow from IP_FARM to any port 9000 proto tcp`.
