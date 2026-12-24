"""Offline evaluation: no private documents, embeddings, or paid API calls."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
import os
import subprocess
import sys

import pytest
from nursing_rag.evaluate import evaluate
from nursing_rag.search import Index


class FakeIndex:
    def __init__(self, results):
        self.docs = {1: {'id':1,'file':'a.txt','title':'示範 A','type':'case'},
                     2: {'id':2,'file':'b.txt','title':'示範 B','type':'case'}}
        self.results=iter(results)
        self.search=Mock(side_effect=lambda *args,**kwargs:[SimpleNamespace(doc_id=i) for i in next(self.results)])


def questions(tmp_path, content):
    p=tmp_path/'questions.tsv';p.write_text(content,encoding='utf8');return p


@pytest.mark.parametrize('text',['','  \n  # note\n','missing tab','\tquestion','a.txt\t  '])
def test_invalid_input_does_not_initialize_index_or_call_api(tmp_path,text):
    with patch('nursing_rag.evaluate.Index') as constructor:
        with pytest.raises(ValueError):evaluate(questions(tmp_path,text))
        constructor.assert_not_called()


def test_bom_comments_and_whitespace_are_accepted(tmp_path):
    idx=FakeIndex([[1]])
    r=evaluate(questions(tmp_path,'\ufeff # note\n a.txt \t sample question \n'),idx,rewrite=None,rerank_model=None)
    assert r['hit1']==r['hit5']==r['mrr']==1
    idx.search.assert_called_once_with('sample question',5,rewrite=None,rerank_model=None)


def test_missing_reference_is_validated_before_any_search(tmp_path):
    idx=FakeIndex([[1]])
    with pytest.raises(ValueError):evaluate(questions(tmp_path,'a.txt\tone\nmissing.txt\ttwo\n'),idx)
    idx.search.assert_not_called()


def test_no_results_count_as_miss_instead_of_crashing(tmp_path):
    r=evaluate(questions(tmp_path,'a.txt\tone\n'),FakeIndex([[]]))
    assert r['n']==1 and r['hit1']==r['hit5']==r['mrr']==0
    assert r['empty_results']==1 and r['misses'][0][2]=='沒有搜尋結果'


def test_rank_metrics_and_empty_results_are_averaged(tmp_path):
    r=evaluate(questions(tmp_path,'a.txt\tone\na.txt\ttwo\na.txt\tthree\n'),FakeIndex([[1],[2,1],[]]))
    assert r['hit1']==pytest.approx(1/3)
    assert r['hit5']==pytest.approx(2/3)
    assert r['mrr']==pytest.approx(.5)
    assert r['empty_results']==1 and len(r['misses'])==2


def test_unknown_search_document_has_clear_error(tmp_path):
    with pytest.raises(RuntimeError,match='不存在的文件'):
        evaluate(questions(tmp_path,'a.txt\tone\n'),FakeIndex([[999]]))


def empty_index():
    idx=Index.__new__(Index)
    idx.chunks=[];idx.docs={1:{'type':'case'}}
    idx.vector_scores=Mock(side_effect=AssertionError('must not call embedding API'))
    return idx


def test_blank_query_rejected_before_paid_work():
    idx=empty_index()
    with patch('nursing_rag.search.rewrite_query') as rewrite:
        with pytest.raises(ValueError):idx.search(' \n ')
        rewrite.assert_not_called();idx.vector_scores.assert_not_called()


@pytest.mark.parametrize('top',[0,-1])
def test_zero_or_negative_limit_does_not_call_models(top):
    idx=empty_index();idx.chunks=[{'text':'sample'}]
    with patch('nursing_rag.search.rewrite_query') as rewrite:
        assert idx.search('sample',top=top)==[]
        rewrite.assert_not_called();idx.vector_scores.assert_not_called()


def test_empty_index_does_not_call_models():
    idx=empty_index()
    with patch('nursing_rag.search.rewrite_query') as rewrite:
        assert idx.search('sample')==[]
        rewrite.assert_not_called()


def test_nonmatching_type_does_not_call_models():
    idx=empty_index();idx.chunks=[{'text':'sample'}]
    with patch('nursing_rag.search.rewrite_query') as rewrite:
        assert idx.search('sample',types={'ebn'})==[]
        rewrite.assert_not_called();idx.vector_scores.assert_not_called()


def test_invalid_rerank_pool_is_rejected_before_paid_work():
    idx=empty_index();idx.chunks=[{'text':'sample'}]
    with patch('nursing_rag.search.rewrite_query') as rewrite:
        with pytest.raises(ValueError):idx.search('sample',pool=0,rerank_model='test-model')
        rewrite.assert_not_called()


@pytest.mark.parametrize('args,message',[(['  '],'請先輸入搜尋內容'),(['sample','--top','0'],'--top 必須大於 0'),(['sample','--top','-1'],'--top 必須大於 0')])
def test_search_cli_rejects_invalid_input_before_loading_index(tmp_path,args,message):
    env=dict(os.environ,OPENROUTER_API_KEY='',NURSING_RAG_DIR=str(tmp_path/'missing-index'))
    result=subprocess.run([sys.executable,'-m','nursing_rag.search',*args],env=env,capture_output=True,text=True)
    assert result.returncode==2 and message in result.stderr
    assert 'Traceback' not in result.stderr and 'OPENROUTER_API_KEY' not in result.stderr
