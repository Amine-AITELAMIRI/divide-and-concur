from scripts.evaluate_review import evaluate

def test_varied_team_and_project_fixtures():
    result=evaluate()
    assert [c['members'] for c in result['cases']]==[1,2,3,4,8]
    assert all(c['seeded_omission_detected'] and c['all_active_owned'] and c['deterministic'] for c in result['cases'])
    assert all(c['clean_findings']==0 for c in result['cases'])
    assert result['cases'][-1]['method'].startswith('beam')
