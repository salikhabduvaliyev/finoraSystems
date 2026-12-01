#!/bin/bash
# Finora Systems — PythonAnywhere'ga bitta buyruq bilan joylash va yangilash.
#
# Birinchi marta (PythonAnywhere → Consoles → Bash):
#   git clone https://github.com/salikhabduvaliyev/finoraSystems.git ~/finora && bash ~/finora/deploy/pythonanywhere.sh
#
# Keyingi yangilashlar uchun:
#   bash ~/finora/deploy/pythonanywhere.sh
#
# Skript qayta ishga tushirilsa ham xavfsiz: bor narsani qayta yaratmaydi, kontentni ustidan yozmaydi.
set -euo pipefail

APP_DIR="$HOME/finora"
VENV="$HOME/.virtualenvs/finora-venv"
DEFAULT_DOMAIN="$(echo "$USER" | tr '[:upper:]' '[:lower:]').pythonanywhere.com"
DOMAIN="$DEFAULT_DOMAIN"   # o'z domeningiz ulangan bo'lsa, quyida API orqali aniqlanadi
API="https://www.pythonanywhere.com/api/v0/user/$USER"

step() { echo; echo "==> $*"; }

# Butun skript funksiya ichida: bash uni oldin to'liq o'qiydi, shuning uchun git pull
# skriptning o'zini yangilasa ham ish buzilmaydi.
main() {
cd "$APP_DIR"

step "Kodni yangilash (git pull)"
git fetch -q origin
# Serverda admin orqali yuklangan, keyin GitHub'ga ham qo'shilgan fayllar: aynan bir xil bo'lsa,
# git versiyasi bilan almashtiriladi (aks holda git pull "ustidan yozilmaydi" deb to'xtaydi).
# Farq qiladigan fayllarga tegilmaydi.
git diff --name-only --diff-filter=A HEAD origin/main | while read -r f; do
  if [ -f "$f" ] && [ "$(git hash-object "$f")" = "$(git rev-parse "origin/main:$f")" ]; then
    rm "$f"
  fi
done
# API orqali to'g'ridan-to'g'ri yuklangan (kuzatiladigan) fayllar: mazmuni HEAD dan keyingi biror
# commit bilan bir xil bo'lsa (ya'ni GitHub'da bor), HEAD holatiga qaytariladi — merge yangisini qo'yadi.
# GitHub'da yo'q o'zgarishlarga tegilmaydi.
git diff --name-only --diff-filter=M | while read -r f; do
  have="$(git hash-object "$f")"
  for c in $(git rev-list HEAD..origin/main -- "$f"); do
    if [ "$(git rev-parse -q --verify "$c:$f" || true)" = "$have" ]; then
      git checkout -q HEAD -- "$f"
      break
    fi
  done
done
git merge --ff-only -q origin/main || echo "   (git pull o'tkazib yuborildi — serverda farq qiladigan fayllar bor)"

step "Python versiyasini tanlash"
PYBIN=""
for v in 3.13 3.12 3.11 3.10; do
  if [ -x "/usr/bin/python$v" ]; then PYBIN="/usr/bin/python$v"; PYVER="$v"; break; fi
done
[ -n "$PYBIN" ] || { echo "Python 3.10+ topilmadi"; exit 1; }
echo "   $PYBIN"

step "Virtual muhit va kutubxonalar"
[ -d "$VENV" ] || "$PYBIN" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r requirements.txt
PY="$VENV/bin/python"

step "Maxfiy sozlamalar (.env)"
if [ ! -f .env ]; then
  {
    echo "DJANGO_SECRET_KEY=$("$PY" -c 'import secrets;print(secrets.token_urlsafe(50))')"
    echo "DJANGO_DEBUG=0"
    echo "DJANGO_ALLOWED_HOSTS=$DOMAIN"
  } > .env
  chmod 600 .env
  echo "   yaratildi"
else
  echo "   bor, o'zgartirilmadi"
fi

step "Baza"
"$PY" manage.py migrate --noinput
if [ "$("$PY" manage.py shell -c 'from core.models import Service; print(Service.objects.exists())' 2>/dev/null | tail -1)" != "True" ]; then
  echo "   bo'sh baza — boshlang'ich kontent yuklanmoqda"
  "$PY" manage.py loaddata initial_content
fi

step "Tarjimalar (UZ / EN / RU)"
# Mavjud matnlarni o'zbekcha maydonlarga ko'chirish (faqat bo'shlarini), so'ng EN/RU ni lug'atdan to'ldirish.
# Ikkalasi ham admin'da qo'lda yozilgan matnlar ustidan yozmaydi.
"$PY" manage.py update_translation_fields core > /dev/null
"$PY" manage.py fill_translations
"$PY" manage.py link_cases   # sohasi belgilanmagan keyslarni yo'nalishi bo'yicha bog'lash

step "Statik fayllar"
"$PY" manage.py collectstatic --noinput -v 0

if [ "$("$PY" manage.py shell -c 'from django.contrib.auth.models import User; print(User.objects.filter(is_superuser=True).exists())' 2>/dev/null | tail -1)" != "True" ]; then
  step "Admin foydalanuvchi yaratish (login va parolni o'zingiz kiriting)"
  "$PY" manage.py createsuperuser
fi

step "Web ilova sozlamalari"
if [ -z "${API_TOKEN:-}" ]; then
  cat <<EOF
   API token topilmadi, shuning uchun web ilova sozlamalari o'tkazib yuborildi.
   - Sayt allaqachon sozlangan bo'lsa: Web bo'limida yashil "Reload" tugmasini bosing — tayyor.
   - Birinchi joylash bo'lsa: Account → "API Token" → "Create a new API token",
     so'ng YANGI Bash konsolda skriptni qayta ishga tushiring.
EOF
  exit 0
fi
AUTH="Authorization: Token $API_TOKEN"

# Shu papkaga ulangan web ilovani topamiz. Nomi o'z domeningizga (masalan www.finorasystems.uz)
# o'zgartirilgan bo'lsa ham o'sha ilova yangilanadi, ikkinchisi yaratilmaydi.
if ! WEBAPPS="$(curl -sf -H "$AUTH" "$API/webapps/")"; then
  echo "   API javob bermadi (token eskirgan bo'lishi mumkin). Web bo'limida Reload tugmasini bosing."
  exit 1
fi
FOUND="$(printf '%s' "$WEBAPPS" | "$PY" "$APP_DIR/deploy/find_webapp.py" "$APP_DIR" "$DEFAULT_DOMAIN")"
if [ -n "$FOUND" ]; then
  DOMAIN="$FOUND"
else
  curl -sf -H "$AUTH" -X POST "$API/webapps/" \
    -d "domain_name=$DOMAIN" -d "python_version=python${PYVER/./}" > /dev/null
  echo "   web ilova yaratildi: $DOMAIN"
fi
echo "   domen: $DOMAIN"
curl -sf -H "$AUTH" -X PATCH "$API/webapps/$DOMAIN/" \
  -d "virtualenv_path=$VENV" -d "source_directory=$APP_DIR" > /dev/null
# HTTPS faqat standart manzilda avtomatik majburlanadi. O'z domeningizda avval sertifikat kerak,
# shuning uchun u yerda Force HTTPS'ni sertifikatdan keyin Web bo'limida o'zingiz yoqasiz.
if [ "$DOMAIN" = "$DEFAULT_DOMAIN" ]; then
  curl -sf -H "$AUTH" -X PATCH "$API/webapps/$DOMAIN/" -d "force_https=true" > /dev/null
fi

WSGI="/var/www/${DOMAIN//./_}_wsgi.py"
cat > "$WSGI" <<EOF
import os, sys
path = '$APP_DIR'
if path not in sys.path:
    sys.path.insert(0, path)
os.environ['DJANGO_SETTINGS_MODULE'] = 'finora.settings'
from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
EOF
echo "   WSGI: $WSGI"

EXISTING="$(curl -sf -H "$AUTH" "$API/webapps/$DOMAIN/static_files/")"
for pair in "/static/|$APP_DIR/staticfiles" "/media/|$APP_DIR/media"; do
  url="${pair%%|*}"; dir="${pair##*|}"
  if ! echo "$EXISTING" | grep -q "\"url\": *\"$url\""; then
    curl -sf -H "$AUTH" -X POST "$API/webapps/$DOMAIN/static_files/" -d "url=$url" -d "path=$dir" > /dev/null
    echo "   static: $url -> $dir"
  fi
done

step "Qayta ishga tushirish (Reload)"
curl -sf -H "$AUTH" -X POST "$API/webapps/$DOMAIN/reload/" > /dev/null

echo
echo "Tayyor!  Sayt:  https://$DOMAIN"
echo "         Admin: https://$DOMAIN/admin/"
echo "Telegram bildirishnoma uchun: Admin → Sayt sozlamalari → bot token va chat ID'larni kiriting."
}

main "$@"
