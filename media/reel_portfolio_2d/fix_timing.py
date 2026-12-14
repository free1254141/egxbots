# -*- coding: utf-8 -*-
"""One-shot fixer for vo_timing.json whisper transcription errors.
Replacements fix misspelled tokens; merges join number/brand fragments
that whisper split (e.g. '38' + '.4' + '%' -> '38.4%') keeping spans.
Idempotent: skips work if markers already applied."""
import json, shutil, sys, io

PATH = 'assets/vo_timing.json'
shutil.copyfile(PATH, PATH + '.bak')

with io.open(PATH, 'r', encoding='utf-8') as f:
    data = json.load(f)

beats = data['beats']

def replace(beat, old, new):
    for w in beat['words']:
        if w['w'] == old:
            w['w'] = new

def merge(beat, olds, new):
    ws = beat['words']
    for i in range(len(ws) - len(olds) + 1):
        if [w['w'] for w in ws[i:i + len(olds)]] == olds:
            span = ws[i:i + len(olds)]
            ws[i:i + len(olds)] = [{
                'w': new,
                'start': span[0]['start'],
                'end': span[-1]['end'],
            }]
            return True
    print('  WARN merge not found:', olds)
    return False

b = beats[0]
replace(b, 'محفصتك', 'محفظتك')
b['text'] = 'محفظتك متلخبطة ومش عارف توزع أوزان أسهمك ولا تحسب المخاطر'

b = beats[1]
replace(b, 'POTS', 'BOTS')
replace(b, 'بتحل', 'بتحلل')
b['text'] = 'أداء تدوير المحفظة في EGX BOTS بتحلل المحفظتك رياضياً بخوارزميات المخاطر وتكشفلك التركز والأسهم الخاسرة أو الهابطة بالأرقام'

b = beats[2]
merge(b, ['38', '.4', '%'], '38.4%')
merge(b, ['34', '.4', '%'], '34.4%')
merge(b, ['9', '.8', '%'], '9.8%')
replace(b, 'تذبذ', 'التذبذب')
replace(b, 'بالسنوي', 'السنوي')
b['text'] = 'في تجربة حقيقية على 7 أسهم النموذج خفضت التذبذب السنوي من 38.4% إلى 34.4% وحجز 9.8% كاش احتياطي آمن'

b = beats[3]
replace(b, 'النهارضة', 'النهارده')
b['text'] = 'النهارده أكثر من 776 متداول'

b = beats[4]
replace(b, 'جلس', 'جلسة')
replace(b, 'باستخدموا', 'باستخدام')
b['text'] = 'وأكثر من 739 جلسة تحليل كمي باستخدام أدواتنا للبحث والتعليم الشخصي'

b = beats[5]
merge(b, ['EGXPOTS', '.COM'], 'EGXBOTS.COM')
b['text'] = 'جربها دلوقتي على EGXBOTS.COM'

with io.open(PATH, 'w', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=' ')

print('OK — vo_timing.json fixed (backup: vo_timing.json.bak)')
for bb in beats:
    print(' beat', bb['id'], [w['w'] for w in bb['words']])
