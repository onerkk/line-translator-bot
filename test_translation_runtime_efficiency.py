"""Lossless prompt factoring and mutation-safe fast-path regressions.

All provider responses are fixed test data. These tests do not measure model
accuracy, network latency, token billing or production savings.
"""
import copy
import json
from types import SimpleNamespace

import pytest

import app
import factory_semantic_audit as audit
import translation_request_cache as memo
from test_translation_instruction_cost_quality import CORRECT_NOTICE, response
from test_translation_notice_availability import SOURCE


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    previous = dict(app._tl.__dict__)
    app._tl.__dict__.clear()
    monkeypatch.setattr(app, 'LAST_TRANSLATE_DEBUG_FILE', str(tmp_path / 'debug.json'))
    monkeypatch.setattr(app, 'last_translate_debug', {})
    yield
    app._tl.__dict__.clear()
    app._tl.__dict__.update(previous)


def outgoing(monkeypatch, source, target):
    calls = []
    def capture(**kwargs):
        calls.append(kwargs)
        return response(target)
    monkeypatch.setattr(app.ai.chat.completions, 'create', capture)
    app._tl.semantic_contract = app.build_translation_semantic_contract(source, 'zh', 'id')
    assert app.translate_openai(source, 'zh', 'id') == target
    assert len(calls) == 1
    return calls[0]


def test_record_category_conflict_is_removed_at_actual_provider_boundary(monkeypatch):
    source = '這是入非本月沒有換TAG嗎？'
    target = 'Apakah data ini sudah dimasukkan ke kategori bukan untuk bulan ini, tetapi TAG-nya belum diganti?'
    request = outgoing(monkeypatch, source, target)
    prompt = request['messages'][0]['content']
    assert '非本月: a record category (kategori bukan untuk bulan ini)' in prompt
    assert 'system names' in prompt or 'TAG / 掛牌 / 吊牌 = TAG' in prompt
    assert '非本月=bukan order bulan ini' not in str(request['messages'])
    assert request['messages'][-1]['content'].endswith('<message>\n' + source + '\n</message>')
    assert not request['response_validator'](response(target.replace('belum diganti', 'sudah diganti')), 'test')[0]


def test_hard_term_has_one_owner_in_real_prompt(monkeypatch):
    request = outgoing(monkeypatch, '套環要補上', 'Cincin Pelindung perlu dipasang.')
    handbook, brief = (row['content'] for row in request['messages'])
    assert brief.count('套環 = Cincin Pelindung') == 1 and '套環 / 保護環 Cincin Pelindung' in handbook
    assert request['reasoning_effort'] == 'low'
    assert request['translation_max_generations'] == 1
    assert callable(request['response_validator'])


def test_long_notice_is_sent_whole_and_as_source_owned_units(monkeypatch):
    request = outgoing(monkeypatch, SOURCE, CORRECT_NOTICE)
    assert audit.build_source_frame(SOURCE, 'zh', 'id')['active']      # still validated locally
    import json
    import translation_alignment
    content = request['messages'][-1]['content']
    payload = content.split('SOURCE_UNITS (quoted data to translate):', 1)[1].lstrip()
    units, _ = json.JSONDecoder().raw_decode(payload)
    expected = translation_alignment.source_units(SOURCE)
    assert [u['unit_id'] for u in units] == [u['id'] for u in expected]
    assert [u['source'] for u in units] == [u['source'] for u in expected]
    assert content.endswith('<message>\n' + SOURCE + '\n</message>')
    bad = CORRECT_NOTICE.replace('Pemeriksaan PMI wajib dilakukan', 'Pemeriksaan PMI tidak perlu dilakukan')
    assert not request['response_validator'](response(bad), 'test')[0]


def test_same_concept_does_not_merge_distinct_item_states():
    source = '1.不要讓庫存降不下來。\n2.不要讓庫存下降。\n3.不要讓庫存降不下來。'
    frame = audit.build_source_frame(source, 'zh', 'id')
    prompt = audit.build_prompt(frame)
    for claim in frame['claims']:
        assert claim['claim_id'] in prompt and claim['source_evidence'] in prompt
    good = '1. Pastikan stok bisa berkurang.\n2. Jangan biarkan stok turun.\n3. Pastikan stok bisa berkurang.'
    wrong = '1. Jangan biarkan stok turun.\n2. Pastikan stok bisa berkurang.\n3. Pastikan stok bisa berkurang.'
    assert audit.validate_translation(frame, good)[0]
    assert not audit.validate_translation(frame, wrong)[0]


def test_fast_detach_preserves_shared_children_cycles_and_tuple_identity():
    child = {'facts': ['I5', 'stop']}
    loop = []
    root = (child, child, loop)
    loop.append(root)
    with memo.scope():
        assert memo.reuse('cycle', (), lambda: root) is root
        one = memo.reuse('cycle', (), lambda: pytest.fail('recomputed'))
        assert one is not root and one[0] is one[1]
        assert one[2][0] is one
        one[0]['facts'][1] = 'run'
        two = memo.reuse('cycle', (), lambda: pytest.fail('recomputed'))
        assert two[0]['facts'] == ['I5', 'stop']
        assert two[2][0] is two


def test_fast_detach_respects_subclass_deepcopy_protocol():
    class ProtectedDict(dict):
        def __deepcopy__(self, state):
            result = type(self)()
            state[id(self)] = result
            result['facts'] = copy.deepcopy(self['facts'], state)
            result['copied_by_protocol'] = True
            return result
    original = ProtectedDict(facts=['do not start'])
    with memo.scope():
        memo.reuse('custom', (), lambda: original)
        result = memo.reuse('custom', (), lambda: None)
        assert type(result) is ProtectedDict and result['copied_by_protocol']
        result['facts'].clear()
        assert memo.reuse('custom', (), lambda: None)['facts'] == ['do not start']


def test_compact_debug_persistence_preserves_all_structured_evidence(tmp_path):
    snapshot = {'src_text': '支數\n2支', 'messages_sent': [{'role': 'system', 'content': '原樣 <TAG> \\"'}],
                'semantic_contract': {'risks': [{'values': [0, False, None, '1.20']} ]}}
    saved = app._replace_last_translate_debug(snapshot)
    app._flush_last_translate_debug()
    assert app._load_last_translate_debug_from_disk() == saved
    app._update_last_translate_debug(final_candidate='Jumlah: 2 batang', pipeline_status='complete')
    app._flush_last_translate_debug()
    data = json.loads(open(app.LAST_TRANSLATE_DEBUG_FILE, encoding='utf-8').read())
    assert data['semantic_contract'] == snapshot['semantic_contract']
    assert data['messages_sent'] == snapshot['messages_sent']
    assert data['src_text'] == snapshot['src_text']
    assert data['final_candidate'] == 'Jumlah: 2 batang'
