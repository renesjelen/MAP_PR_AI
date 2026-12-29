def size(rows):
    if rows is None:
        return {'outcome':'error', 'value':'MISSING', 'state':'idle'}
    count = sum(1 for _ in rows)
    return {'outcome':'return', 'value':count, 'state':'complete'}
