def size(rows):
    if rows is None:
        return {'outcome':'error', 'value':'MISSING', 'state':'idle'}
    return {'outcome':'return', 'value':len(rows), 'state':'complete'}
