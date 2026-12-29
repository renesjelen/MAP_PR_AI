"""Run only the packaged checkout example. Supply the path of a prepared working copy."""
from pathlib import Path
import runpy
import sys
from projectmap.freshness import local, sha
from projectmap.observations import Recorder

if __name__ == '__main__':
    root=Path(sys.argv[1]).resolve(strict=True)
    file=local(root,'demo.py')
    original=Path(__file__).parent/'polyglot/demo.py'
    if sha(original)!=sha(file):
        raise SystemExit('Ожидалась неизменённая копия учебного demo.py')
    demo=runpy.run_path(str(file))
    with Recorder(root,sys.argv[2] if len(sys.argv)>2 else 'cart',profile='demo'):
        for i in range(3):
            result=demo['checkout']([2,i])
            if result!=2+i:
                raise RuntimeError('Неверная сумма заказа')
    print('Проверено 3 расчёта. Запись сохранена.')
