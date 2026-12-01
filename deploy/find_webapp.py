"""PythonAnywhere API javobidan (stdin) loyiha papkasiga ulangan web ilova domenini chiqaradi.

    curl .../webapps/ | python find_webapp.py /home/USER/finora user.pythonanywhere.com

Avval loyiha papkasi, keyin standart domen bo'yicha qidiradi. Topilmasa bo'sh qator chiqaradi.
"""
import json
import sys


def find(webapps, app_dir, default_domain):
    for w in webapps:
        if (w.get('source_directory') or '').rstrip('/') == app_dir.rstrip('/'):
            return w['domain_name']
    for w in webapps:
        if w['domain_name'].lower() == default_domain.lower():
            return w['domain_name']
    return ''


if __name__ == '__main__':
    print(find(json.load(sys.stdin), sys.argv[1], sys.argv[2]))
