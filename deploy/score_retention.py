"""Score manually labelled paired observations using the deployed RGB-D verifier offline.

Run with the Ultron source on PYTHONPATH and the registered OpenCV interpreter:
    python deploy/score_retention.py <bundle-directory> <manifest.json> <scores.json>
Class labels come only from the manifest; no LADDER evaluator or simulator is loaded.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import cv2

from agentic.adapters.rgbd_evidence import assess, unknown


def statistics(samples):
    known = [s for s in samples if s['truth'] in ('PASS', 'FAIL')]
    decided = [s for s in known if s['prediction']['status'] in ('PASS', 'FAIL')]
    negatives = [s for s in known if s['truth'] == 'FAIL']
    correct = sum(s['prediction']['status'] == s['truth'] for s in decided)
    false_pass = sum(s['prediction']['status'] == 'PASS' for s in negatives)
    uncertain = sum(s['prediction']['status'] == 'UNKNOWN' for s in samples)
    def rate(n, d):
        return n / d if d else None
    return dict(samples=len(samples), known_truth=len(known), determinate=len(decided),
                correct=correct, false_pass=false_pass, ground_truth_negative=len(negatives),
                unknown=uncertain, unknown_rate=rate(uncertain, len(samples)),
                selective_accuracy=rate(correct, len(decided)), overall_correct=rate(correct, len(known)),
                false_pass_rate=rate(false_pass, len(negatives)))


def score(root, manifest):
    cv2.setNumThreads(1)
    samples = []
    groups = defaultdict(list)
    for sample in manifest:
        try:
            if sample.get('missing_input'):
                prediction = unknown(sample['missing_input'])
            else:
                prediction = assess(root / sample['folder'] / 'observations', sample['inputs'])
        except (ValueError, OSError, IndexError, KeyError, TypeError, cv2.error) as exc:
            prediction = unknown(str(exc))
        result = {**sample, 'prediction': prediction}
        samples.append(result)
        groups['all'].append(result)
        groups['category/' + sample['category']].append(result)
        groups[sample['split']].append(result)
        groups[sample['split'] + '/' + sample['category']].append(result)
    return dict(samples=samples, statistics={k: statistics(v) for k,v in groups.items()})


if __name__ == '__main__':
    root, manifest, output = map(Path, sys.argv[1:])
    records = score(root, json.loads(manifest.read_text(encoding='utf8')))
    output.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding='utf8')
