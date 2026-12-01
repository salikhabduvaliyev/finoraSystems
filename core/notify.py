"""Yangi ariza haqida Telegramga xabar (bir yoki bir nechta chat ID ga) — yo'qolmaydigan navbat bilan.

PythonAnywhere'ning bepul tarifida internetga proksi orqali chiqiladi va u Telegram'ga ulanishda
ba'zan "Tunnel connection failed: 503" qaytaradi. Shuning uchun:

1. ariza avval navbat fayliga yoziladi (tg_outbox/<ariza_id>.json), keyin darhol bir necha marta yuboriladi;
2. yetib bormagan chatlar navbatda qoladi va saytga keyingi tashriflarda (javob qaytgandan keyin) qayta yuboriladi;
3. har bir chat alohida hisoblanadi — xabar yetib borgan chatga ikkinchi marta yuborilmaydi.

Navbat faylida faqat ariza raqami va chat ID'lar bor: mijoz ma'lumotlari va bot tokeni yozilmaydi.
"""
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from html import escape
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone, translation

from .models import Lead, SiteSettings

log = logging.getLogger('core')

QUICK_DELAYS = (0, 0.5, 1.5)    # ariza kelganda darhol urinishlar orasidagi kutish (soniya)
MAX_AGE = 3 * 24 * 3600         # shu vaqtgacha avtomatik qayta uriniladi, keyin faqat admin'dan qo'lda
MAX_DELAY = 15 * 60             # avtomatik urinishlar orasidagi eng uzun tanaffus
STALE_LOCK = 5 * 60             # jarayon o'rtada to'xtab qolgan bo'lsa, qulf shundan keyin ochiladi
FLUSH_EVERY = 60                # navbat ko'pi bilan shuncha soniyada bir marta tekshiriladi


def _dir():
    return Path(settings.TG_OUTBOX_DIR)


def _path(lead_id):
    return _dir() / f'{int(lead_id)}.json'


def _write(path, item):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(item, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def _config():
    s = SiteSettings.load()
    chats = list(dict.fromkeys(c for c in re.split(r'[\s,;]+', s.tg_chat_id or '') if c))
    return (s.tg_bot_token or '').strip(), chats


def _payload(lead):
    digits = re.sub(r'\D', '', lead.phone or '')
    with translation.override('uz'):  # admin xabari doim o'zbekcha
        text = '\n'.join(x for x in [
            '🔔 <b>Yangi ariza — Finora Systems</b>\n',
            f'👤 <b>Ism:</b> {escape(lead.name)}',
            f'📞 <b>Telefon:</b> <code>{escape(lead.phone)}</code>',
            lead.service and f'🧩 <b>Xizmat:</b> {escape(lead.service)}',
            lead.message and f'💬 <b>Xabar:</b> <i>{escape(lead.message)}</i>',
            f'📍 <b>Manba:</b> {escape(lead.source_label)}',
            lead.page and f'🔗 <b>Sahifa:</b> {escape(lead.page)}',
            lead.lang and lead.lang != 'uz' and f'🌐 <b>Til:</b> {lead.lang.upper()}',
            # Xabar kechikib borsa ham ariza kelgan asl vaqt ko'rinadi
            f"⏰ <b>Vaqt:</b> {timezone.localtime(lead.created_at).strftime('%d.%m.%Y %H:%M')}",
        ] if x)
    payload = {'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
    if digits:
        payload['reply_markup'] = {'inline_keyboard': [[
            {'text': '💬 Telegramdan yozish', 'url': f'https://t.me/+{digits}'}]]}
    return payload


def _post(token, chat, payload):
    """Bitta chatga yuborish -> ('ok' | 'retry' | 'fail', xato matni)."""
    req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage',
                                 data=json.dumps({**payload, 'chat_id': chat}).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        # urllib PythonAnywhere proksisini (HTTPS_PROXY) avtomatik ishlatadi
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
        return 'ok', ''
    except urllib.error.HTTPError as e:  # Telegram'ning o'zi javob berdi
        try:
            text = json.loads(e.read()).get('description', '')
        except Exception:
            text = ''
        # 429 va 5xx — vaqtinchalik; boshqasi (noto'g'ri token, chat topilmadi …) sozlamani tuzatishni talab qiladi
        return ('retry' if e.code == 429 or e.code >= 500 else 'fail'), f'{e.code} {text}'.strip()
    except Exception as e:  # proksi yoki tarmoq xatosi
        return 'retry', str(e)[:200]


def _deliver(lead_id, delays=(0,)):
    """Navbatdagi bitta arizani yuborish. Qulf tufayli ikki jarayon bir arizani bir vaqtda yubormaydi."""
    path = _path(lead_id)
    lock = path.with_suffix('.lock')
    try:
        os.replace(path, lock)  # atomik: faqat bitta jarayon ola biladi
        os.utime(lock)
    except OSError:
        return False

    item = None
    try:
        item = json.loads(lock.read_text(encoding='utf-8'))
        lead = Lead.objects.filter(pk=lead_id).first()
        token, _ = _config()
        if lead and token:
            payload = _payload(lead)
            for n, delay in enumerate(delays, 1):
                time.sleep(delay)
                retry = []
                for chat in item['chats']:
                    state, error = _post(token, chat, payload)
                    if state == 'ok':
                        log.info('Telegram: ariza #%s yuborildi (%s-urinish)', lead_id, item['tries'] + n)
                        continue
                    item['error'] = error
                    log.warning('Telegram: ariza #%s yuborilmadi (%s-urinish): %s', lead_id, item['tries'] + n, error)
                    (retry if state == 'retry' else item['failed']).append(chat)
                item['chats'] = retry
                if not retry:
                    break
            item['tries'] += n
        elif lead is None:  # ariza o'chirilgan
            item['chats'], item['failed'] = [], []
        item['next'] = time.time() + min(60 * 2 ** min(item['tries'] // 3, 6), MAX_DELAY)
        return not item['chats'] and not item['failed']
    finally:
        # Yuborilmagan chat qolsa (yoki kutilmagan xato bo'lsa) — navbatga qaytaramiz
        if item is None:
            os.replace(lock, path)
        else:
            if item['chats'] or item['failed']:
                _write(path, item)
            lock.unlink(missing_ok=True)


def notify_lead(lead):
    """Arizani navbatga qo'yish va darhol yuborish. Xato arizani saqlashga hech qachon xalaqit bermaydi."""
    try:
        token, chats = _config()
        if not token or not chats:
            log.warning('Telegram: ariza #%s uchun bot token yoki chat ID kiritilmagan', lead.pk)
            return False
        _write(_path(lead.pk), {'chats': chats, 'failed': [], 'tries': 0, 'error': '',
                                'created': time.time(), 'next': 0})
        return _deliver(lead.pk, QUICK_DELAYS)
    except Exception:
        log.exception('Telegram: ariza #%s ni yuborishda kutilmagan xato', lead.pk)
        return False


def status(lead_id):
    """Admin ro'yxati uchun: navbatdagi yozuv (bo'lmasa None)."""
    path = _path(lead_id)
    for p in (path, path.with_suffix('.lock')):
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
    return None


def flush(limit=2):
    """Vaqti kelgan arizalarni qayta yuborish (har biriga bitta urinish)."""
    if not _dir().is_dir():
        return
    now = time.time()
    for lock in _dir().glob('*.lock'):  # jarayon o'rtada to'xtagan bo'lsa
        try:
            if now - lock.stat().st_mtime > STALE_LOCK:
                os.replace(lock, lock.with_suffix('.json'))
        except OSError:
            pass
    done = 0
    for path in sorted(_dir().glob('*.json'), key=lambda p: p.name):
        if done >= limit:
            break
        try:
            item = json.loads(path.read_text(encoding='utf-8'))
            due = item['chats'] and item['next'] <= now and now - item['created'] < MAX_AGE
        except (OSError, ValueError, KeyError):
            continue
        if due:
            done += 1
            _deliver(int(path.stem))


def flush_after_response(**kwargs):
    """request_finished signali: javob mijozga ketgandan keyin ishlaydi, sahifani sekinlashtirmaydi."""
    try:
        if _dir().is_dir() and cache.add('tg-outbox-flush', 1, FLUSH_EVERY):
            flush()
    except Exception:
        log.exception('Telegram navbatini tekshirishda xato')
