# راهنمای نصب و اجرای تستر کیفیت اتصال به استخر

این ابزار با کمک Claude (مدل Claude Haiku 5.5) از Anthropic طراحی شده است و بازبینی، اصلاحات انتشار و نگهداری مخزن با همکاری Gemini انجام شده است.

فایل‌های لازم:
- `pool_network_tester.py` (برنامه‌ی اصلی، فقط کتابخانه‌ی استاندارد Python)
- این راهنما

---

## ۱. قبل از شروع

- به اینترنت نیاز دارید. برای تست، آدرس پول و یک حساب ورکر در آن پول لازم است.
- برنامه با **Python 3.8 یا بالاتر** اجرا می‌شود. نیاز به pip یا اینترنت برای نصب کتابخانه‌ی جداگانه نیست.
- بعد از اجرا، تست را در مرورگر ببینید: `http://127.0.0.1:8080`
- برای توقف برنامه کلید `Ctrl+C` را بزنید.

---

## ۲. وارد کردن آدرس استخر

سه حالت پشتیبانی می‌شود. پورت همیشه لازم است.

```text
btc.viabtc.top:3333
stratum+tcp://btc.viabtc.top:3333
stratum+ssl://HOST:PORT
```

- اگر پیشوند ننویسید، اتصال TCP ساده در نظر گرفته می‌شود.
- برای `stratum+ssl://` آدرس SSL واقعی را از صفحه‌ی راهنمای همان پول بگیرید.
- اگر پورت را ننویسید، برنامه خطا می‌دهد.

---

## ۳. اندروید (Termux)

۱. **Termux** را از **F-Droid** نصب کنید. نسخه‌ی Play Store قدیمی است و کار نمی‌کند.
۲. (اختیاری ولی توصیه‌شده) **Termux:API** را هم از F-Droid نصب کنید. با آن اپراتور، نوع شبکه و SSID و دمای باتری گزارش می‌شود.
۳. Termux را باز کنید و این دستورات را به ترتیب اجرا کنید:

```bash
pkg update -y && pkg upgrade -y
pkg install -y python termux-api
termux-setup-storage
mkdir -p ~/pooltest
cp ~/storage/downloads/pool_network_tester.py ~/pooltest/
cd ~/pooltest
python --version
```

۴. فایل `pool_network_tester.py` باید در پوشه‌ی Downloads گوشی باشد. اگر آن را جای دیگری ذخیره کرده‌اید، مسیر `cp` را تغییر دهید.

۵. برای اینکه تست با خاموش شدن صفحه‌ی گوشی قطع نشود:

```bash
termux-wake-lock
```

۶. اجرای برنامه:

```bash
python pool_network_tester.py
```

۷. در Chrome یا مرورگر دیگر آدرس `http://127.0.0.1:8080` را باز کنید.

**تنظیمات مهم MIUI (Xiaomi):**
- Settings > Apps > Termux > Battery saver > **No restrictions**
- Autostart را برای Termux روشن کنید.
- اگر Termux:API اطلاعات شبکه را نشان نمی‌دهد، برای آن مجوز **موقعیت مکانی** و **تلفن** بدهید.

**پایان دادن به کار:** در Termux کلید `Ctrl+C` را بزنید و سپس:

```bash
termux-wake-unlock
```

---

## ۴. ویندوز (PowerShell)

۱. Python را نصب کنید. روش ساده این دستور است (در PowerShell):

```powershell
winget install -e --id Python.Python.3.12
```

اگر `winget` نبود، نصب‌کننده را از python.org دانلود کنید و **حتماً** گزینه‌ی `Add python.exe to PATH` را در نصب تیک بزنید.

۲. PowerShell را **جدید** باز کنید و بررسی کنید:

```powershell
python --version
```

۳. پوشه و فایل را آماده کنید. فایل `pool_network_tester.py` را در پوشه‌ی `Downloads` بگذارید، سپس:

```powershell
mkdir $HOME\pooltest
copy $HOME\Downloads\pool_network_tester.py $HOME\pooltest\
cd $HOME\pooltest
```

۴. اجرای برنامه:

```powershell
python pool_network_tester.py
```

۵. مرورگر را باز کنید و به `http://127.0.0.1:8080` بروید.

**نکات ویندوز:**
- اگر Windows Firewall پرسید، اجازه بدهید. برنامه فقط روی `127.0.0.1` گوش می‌دهد و از بیرون دیده نمی‌شود.
- اگر پورت ۸۰۸۰ اشغال بود، پورت دیگری را این‌طور انتخاب کنید:

```powershell
python pool_network_tester.py --port 8081
```

- بخش TCP_INFO (RTT کرنل و بازارسال TCP) فقط روی لینوکس و اندروید است. روی ویندوز این بخش نمایش داده نمی‌شود، اما بقیه‌ی تست کار می‌کند.

---

## ۵. لینوکس (Ubuntu / Debian)

```bash
sudo apt update
sudo apt install -y python3
mkdir -p ~/pooltest && cd ~/pooltest
cp ~/Downloads/pool_network_tester.py .
python3 pool_network_tester.py
```

- در توزیع‌های Fedora یا RHEL، به جای `apt` از `sudo dnf install -y python3` استفاده کنید.
- در مرورگر به `http://127.0.0.1:8080` بروید.
- برای پورت دیگر: `python3 pool_network_tester.py --port 8081`

---

## ۶. macOS (اختیاری)

```bash
python3 --version
mkdir -p ~/pooltest && cd ~/pooltest
cp ~/Downloads/pool_network_tester.py .
python3 pool_network_tester.py
```

اگر `python3` نبود، آن را از python.org نصب کنید.

---

## ۷. نحوه‌ی تست

۱. آدرس پول را وارد کنید (یکی از سه حالت بخش ۲).
۲. نام کاربری ورکر و رمز را وارد کنید (رمز معمولاً `x` است).
۳. برای هر شبکه یک برچسب بنویسید، مثلاً `MCI-VPN-FR` یا `IRANCELL-direct`.
۴. مدت تست را انتخاب کنید:
   - ۳ تا ۵ دقیقه: بررسی سریع
   - ۱۰ تا ۱۵ دقیقه: مقایسه‌ی دو شبکه
   - ۳۰ دقیقه یا بیشتر: قطع‌های متناوب
۵. دکمه‌ی **شروع تست** را بزنید.
۶. پس از پایان، امتیاز و حکم کیفیت، جزئیات و تاریخچه‌ی تست‌ها را ببینید.

برای مقایسه‌ی منصفانه، هر شبکه را با **همان پول، همان مدت و همان فاصله‌ی نمونه‌برداری** چند بار تست کنید.

---

## ۸. فایل‌های خروجی

- `pool_network_results.jsonl`: تمام نتایج تست‌ها، کنار فایل برنامه ذخیره می‌شود.
- هشدار حریم خصوصی: این فایل می‌تواند حاوی IP، نام ورکر و اطلاعات شبکه باشد؛ پیش از انتشار عمومی آن را بررسی یا حذف کنید (در `.gitignore` مخزن قرار دارد).

---

## ۹. عیب‌یابی

| مشکل | راه‌حل |
|---|---|
| `python` شناخته نمی‌شود | در ویندوز PowerShell را دوباره باز کنید. اگر باز هم نشد، Python را با گزینه‌ی PATH نصب کنید. در Termux از `python3` هم امتحان کنید. |
| صفحه باز نمی‌شود | مطمئن شوید برنامه در حال اجراست و آدرس `127.0.0.1:8080` است. پورت را با `--port` عوض کنید. |
| `no response` یا `DROP` زیاد | اتصال به پول ناپایدار است یا پول آدرس را مسدود کرده است. اول با TCP ساده و سپس با SSL تست کنید. |
| `CERTIFICATE_VERIFY_FAILED` | گواهی پول نامعتبر یا منقضی است. این مشکل را به پشتیبانی پول اطلاع دهید. برنامه بررسی گواهی را غیرفعال نمی‌کند، چون امنیت را از بین می‌برد. |
| `api.ipify.org` خطا می‌دهد | IP عمومی نشان داده نمی‌شود، اما تست ادامه پیدا می‌کند. |
| قطع شدن تست در گوشی | Battery restriction را برای Termux بردارید و `termux-wake-lock` را اجرا کنید. |

---

## ۱۰. یادداشت

- این ابزار هش نمی‌زند و بار CPU ندارد. فقط اتصال را می‌سنجد.
- accept، reject و stale واقعی با شیر فرستادن سنجیده می‌شوند. این ابزار stale را فقط برآورد می‌کند.
- امتیاز بر اساس آستانه‌های تجربی است. آن را به‌عنوان راهنما در نظر بگیرید، نه قطعیت.
