"""Stable grouping and rankings, including tied counts and sparse inputs."""
import networkx as nx
from projectmap import metrics


def test_ties_across_cutoff():
    files = {f'f{i}': {'group': 'ui' if i%2 else 'server'} for i in range(6)}
    words = {key: [f'word{i}'] for i,key in enumerate(files)}
    row = metrics._community_summary(0,set(files),files,words,{})
    assert (row['group'], row['group_share']) == ('server',0.5)
    assert row['keywords'] == ['word0','word1','word2','word3']


def test_frequency_precedes_name():
    files = {'a': {'group':'a'},'b': {'group':'z'},'c': {'group':'z'}}
    words = {'a':['alpha','zulu'],'b':['zulu'],'c':['beta']}
    row = metrics._community_summary(1,set(files),files,words,{'c':2})
    assert row['group']=='z' and row['keywords']==['zulu','alpha','beta']
    assert row['top_files']==['c','a','b']


def test_misplaced_agrees_with_summary(monkeypatch):
    nodes = [dict(id=k,kind='file',group=k,path=k+'.py') for k in ['z','a']]
    monkeypatch.setattr(metrics,'detect_communities',lambda *_: ([{'z','a'}],0.0))
    result=metrics.enrich(dict(nodes=nodes,edges=[]),metrics.MetricsOptions(misplaced_min_size=2,misplaced_share=.5))
    assert result['communities'][0]['group']=='a'
    assert result['communities'][0]['keywords']==[]
    assert result['misplaced']==[dict(path='z.py',group='z',community=0,community_group='a')]


def test_sparse_input_keeps_node_order(monkeypatch):
    graph=nx.DiGraph()
    linked=['z','a','x','b']
    graph.add_nodes_from(linked+[str(i) for i in range(50)])
    graph.add_weighted_edges_from([('z','a',1),('x','b',1)])
    original=nx.community.louvain_communities
    def check(core,**kw):
        assert list(core)==linked
        return original(core,**kw)
    monkeypatch.setattr(nx.community,'louvain_communities',check)
    parts,_=metrics.detect_communities(graph,metrics.MetricsOptions())
    assert len(graph)==54 and set.union(*parts)==set(linked)
