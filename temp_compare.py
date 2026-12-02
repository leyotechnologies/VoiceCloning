#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json

with open('D:/Claude/VOXORA/outputs/omnivoice/tamil_experiment_001.json', 'r', encoding='utf-8') as f:
    meta = json.load(f)

target = meta['target_text']
transcribed = 'வணக்கம்! இன்று நாம் செயற்கை நுண்ணறிவு பற்றி பேச் விரும்போம்.'

with open('D:/Claude/VOXORA/temp_compare_output.txt', 'w', encoding='utf-8') as f:
    f.write(f'Target text: {target}\n')
    f.write(f'\nTranscribed text: {transcribed}\n')
    f.write(f'\nTarget length: {len(target)}\n')
    f.write(f'Transcribed length: {len(transcribed)}\n')
    f.write(f'\nTarget word count: {len(target.split())}\n')
    f.write(f'Transcribed word count: {len(transcribed.split())}\n')

print("Comparison written to temp_compare_output.txt")
