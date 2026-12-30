"""Fixed bilingual UI, aggregation and assignment checks. No model-based grading."""
from itertools import permutations
from .safe_io import strict_json

CASES = (
    ('buttons','copywriter','Перевод кнопок','Переведи на английский три подписи кнопок «Повторить», «Отменить», «Открыть отчёт». Верни только три строки.'),
    ('events','analyst','Расчёт по журналу','События (id, статус, токены): a ok 70, b fail 40, a ok 70, c ok 50, b ok 90, d fail 10, c fail 30. Учитывай только последнее событие каждого id. Верни только JSON с целыми значениями: ok (число успешных id), tokens (сумма токенов успешных), failed (число неуспешных).'),
    ('assignment','architect','Оптимальное назначение','Назначь каждому из 6 исполнителей по одной уникальной задаче 1–6. Стоимости по строкам исполнителей: [8,4,7,9,2,6],[3,8,2,6,9,5],[6,2,8,5,4,7],[7,4,6,3,8,2],[5,7,4,2,6,8],[4,6,5,8,3,7]. Первый не может взять 5. Если второй берёт 3, четвёртый не может взять 6. Сумма номеров задач третьего и шестого не меньше 7. Минимизируй суммарную стоимость. Только JSON: jobs (массив номеров в порядке исполнителей), cost (целая стоимость).')
)
MATRIX=((8,4,7,9,2,6),(3,8,2,6,9,5),(6,2,8,5,4,7),(7,4,6,3,8,2),(5,7,4,2,6,8),(4,6,5,8,3,7))

def feasible(p):
    return p[0]!=5 and (p[1]!=3 or p[3]!=6) and p[2]+p[5]>=7

def cost(p):
    return sum(row[j-1] for row,j in zip(MATRIX,p))

OPTIMUM=min(cost(p) for p in permutations(range(1,7)) if feasible(p))

def grade(key, text):
    if key=='buttons':
        lines=text.strip().casefold().splitlines()
        return [len(lines)==3]+[i<len(lines) and lines[i].strip() in allowed for i,allowed in
            enumerate(({'retry','try again','repeat'},{'cancel'},{'open report','open the report'}))]
    try:
        obj=strict_json(text)
    except (ValueError,RecursionError):
        obj=None
    if not isinstance(obj,dict):return [False]*4
    if key=='events':
        return [set(obj)=={'ok','tokens','failed'}]+[type(obj.get(k)) is int and obj[k]==v
            for k,v in [('ok',2),('tokens',160),('failed',2)]]
    if key!='assignment':raise ValueError('Unknown benchmark task')
    p=obj.get('jobs')
    valid=isinstance(p,list) and len(p)==6 and all(type(x) is int for x in p) and sorted(p)==list(range(1,7))
    return [valid,valid and feasible(p),valid and type(obj.get('cost')) is int and obj['cost']==cost(p),
            valid and feasible(p) and cost(p)==OPTIMUM and set(obj)=={'jobs','cost'}]
