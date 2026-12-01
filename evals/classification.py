"""Offline, single-label scoring. Inputs must be independently reviewed gold.

This module does not approve gold, evaluate nutrition arithmetic, or select models.
Rates are fractions except accuracy_pct; None means an undefined denominator.
"""


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def score_classification(gold, predictions, labels):
    """Score case-ID mappings without dropping missing/invalid responses.

    Labels must be all nonempty strings or all booleans. A null prediction or
    absent case is missing; other out-of-vocabulary values are invalid. Extra
    prediction IDs are rejected to catch accidental dataset/run mismatches.
    """
    if not isinstance(gold, dict) or not isinstance(predictions, dict):
        raise ValueError('Gold and predictions must be case-ID dictionaries.')
    if not isinstance(labels, (list, tuple)) or not labels:
        raise ValueError('Provide an explicit nonempty label vocabulary.')
    string_labels = all(type(x) is str and x.strip() for x in labels)
    boolean_labels = all(type(x) is bool for x in labels)
    if not (string_labels or boolean_labels) or len(set(labels)) != len(labels):
        raise ValueError('Labels must be unique strings or unique booleans.')

    def valid_label(value):
        return type(value) is type(labels[0]) and value in labels

    if any(not isinstance(k, str) or not k.strip() for k in gold.keys() | predictions.keys()):
        raise ValueError('Case IDs must be nonempty strings.')
    if any(not valid_label(value) for value in gold.values()):
        raise ValueError('Every gold case needs a resolved label in the vocabulary.')
    if predictions.keys() - gold.keys():
        raise ValueError('Prediction IDs do not belong to this gold dataset.')

    rows = []
    confusion = {actual: {predicted: 0 for predicted in labels} for actual in labels}
    for case_id, actual in gold.items():
        predicted = predictions.get(case_id)
        status = 'missing' if predicted is None else 'valid' if valid_label(predicted) else 'invalid'
        correct = status == 'valid' and predicted == actual
        rows.append({'case_id': case_id, 'expected': actual,
                     'predicted': predicted, 'status': status, 'correct': correct})
        if status == 'valid':
            confusion[actual][predicted] += 1

    per_class = {}
    for label in labels:
        tp = sum(r['correct'] and r['expected'] == label for r in rows)
        fp = sum(r['status'] == 'valid' and r['predicted'] == label
                 and r['expected'] != label for r in rows)
        fn = sum(r['expected'] == label and not r['correct'] for r in rows)
        per_class[label] = {'support': tp + fn, 'tp': tp, 'fp': fp, 'fn': fn,
                            'precision': _ratio(tp, tp + fp),
                            'recall': _ratio(tp, tp + fn),
                            'f1': _ratio(2 * tp, 2 * tp + fp + fn)}
    correct = sum(r['correct'] for r in rows)
    total = len(rows)

    def average(weighted):
        # Zero-support classes have no weight in weighted averages. An undefined
        # score with positive weight stays undefined rather than being dropped.
        values = [(m, m['support'] if weighted else 1) for m in per_class.values()]
        values = [(m, weight) for m, weight in values if weight > 0]
        denominator = sum(weight for _, weight in values)
        result = {'support': total}
        for metric in ('precision', 'recall', 'f1'):
            result[metric] = (sum(m[metric] * weight for m, weight in values) / denominator
                              if total and denominator and all(m[metric] is not None for m, _ in values)
                              else None)
        return result

    macro = average(False)
    weighted = average(True)
    return {
        'total': total, 'correct': correct,
        'accuracy_pct': 100 * correct / total if total else None,
        'missing_count': sum(r['status'] == 'missing' for r in rows),
        'invalid_count': sum(r['status'] == 'invalid' for r in rows),
        'valid_response_rate': _ratio(sum(r['status'] == 'valid' for r in rows), total),
        'per_class': per_class, 'confusion_matrix_valid_outputs': confusion,
        'macro_f1': macro['f1'],
        'macro_avg': macro, 'weighted_avg': weighted,
        'cases': rows,
    }


def format_classification_report(scores, *, title='Classification report', class_names=None):
    """Plain text, lesson-style report. Scores use 0-1; support is an item count."""
    names = class_names or {}
    rows = [(str(names.get(label, label)), value) for label, value in scores['per_class'].items()]
    width = max([len(name) for name, _ in rows] + [len('weighted avg')]) + 2

    def value(number):
        return 'N/A' if number is None else f'{number:.4f}'

    def metric_row(label, metrics):
        return (f"{label:>{width}} {value(metrics['precision']):>10} {value(metrics['recall']):>10} "
                f"{value(metrics['f1']):>10} {metrics['support']:>9}")

    lines = [title, f"{'':>{width}} {'precision':>10} {'recall':>10} {'f1-score':>10} {'support':>9}", '']
    lines.extend(metric_row(label, metrics) for label, metrics in rows)
    accuracy = None if scores['accuracy_pct'] is None else scores['accuracy_pct'] / 100
    lines += ['', f"{'accuracy':>{width}} {'':>10} {'':>10} {value(accuracy):>10} {scores['total']:>9}",
              metric_row('macro avg', scores['macro_avg']), metric_row('weighted avg', scores['weighted_avg']), '',
              'Scores use 0-1 (1.0000 = 100%). Support counts expected examples, not correct answers.',
              f"Accuracy = ({scores['correct']} / {scores['total']}) x 100 = " +
              ('N/A' if scores['accuracy_pct'] is None else f"{scores['accuracy_pct']:.2f}%"),
              f"Missing predictions: {scores['missing_count']} | Invalid predictions: {scores['invalid_count']}",
              'N/A means undefined. Macro uses equal class weights; weighted avg uses expected support.',
              'Undefined scores with positive weight keep that average N/A; no failed response is dropped.']
    return '\n'.join(lines)
