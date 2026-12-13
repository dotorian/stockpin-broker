"""Offline provider discovery. Never imports providers or admits live execution.

A source declaration is not runtime availability, market coverage or permission.
The static inventory deliberately leaves dynamic upstream registrations unresolved.
"""
import argparse
import copy
import json
from importlib.resources import files

CANDIDATES = (
    {'id': 'dart', 'website': 'https://opendart.fss.or.kr',
     'keywords': '한국 공시 재무 기업 korean filings financial statements',
     'connection': 'api_key_required', 'package': None},
    {'id': 'kiwoom', 'website': 'https://github.com/Kiwoom-Securities/Kiwoom-REST-API',
     'keywords': '한국 국내 해외 주식 시세 증권사 korean broker stock quotes',
     'connection': 'app_key_pair_required', 'package': 'kiwoom-exec-mcp'},
    {'id': 'yfinance', 'website': 'https://pypi.org/project/openbb-yfinance/',
     'keywords': 'Yahoo 해외 국내 주가 시세 stock price history',
     'connection': 'permission_review_required', 'package': 'openbb-yfinance'},
)


class InvalidCatalogQuery(ValueError):
    pass


class ProviderCatalog:
    """Read the bundled inventory only; no URL/path/plugin execution arguments."""
    def __init__(self, document):
        if (document.get('schema_version') != 1
                or document.get('provider_count') != len(document.get('providers', []))):
            raise ValueError('invalid_catalog')
        entries = copy.deepcopy(document['providers'])
        ids = [p['id'] for p in entries]
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate_provider')
        self.commit = document['commit']
        self.scope = document['scope']
        self._entries = []
        for entry in entries:
            # Built-in catalogue policy is fixed, never inherited from file flags.
            labels = [name for model in entry['declared_models'] for name in model['declared_names']]
            row = {k: entry[k] for k in ('id', 'origin', 'package', 'website', 'source_path', 'source_sha256')}
            row.update({'declared_models': labels,
                        'model_coverage': 'static_declarations_only',
                        'unresolved_model_expressions': entry['unresolved_model_expressions'],
                        'credential_names': entry['credential_names'],
                        'executable': False, 'runtime_verified': False,
                        'rights_status': 'unreviewed', 'integration_status': 'source_only'})
            self._entries.append((row, ' '.join([row['id'], row['package']] + labels).casefold()))
        for candidate in CANDIDATES:
            if candidate['id'] in ids:
                raise ValueError('candidate_collision')
            row = {k: candidate[k] for k in ('id', 'website', 'package', 'connection')}
            row.update({'origin': 'separate-integration-candidate', 'declared_models': [],
                        'model_coverage': 'unverified', 'executable': False,
                        'runtime_verified': False, 'rights_status': 'unreviewed',
                        'integration_status': 'not_implemented'})
            self._entries.append((row, (candidate['id'] + ' ' + candidate['keywords']).casefold()))
        self._entries.sort(key=lambda item: item[0]['id'])

    @classmethod
    def builtin(cls):
        resource = files('market_hub').joinpath('data').joinpath('openbb_catalog.json')
        return cls(json.loads(resource.read_text(encoding='utf-8')))

    def search(self, query='', limit=20, offset=0):
        if (type(query) is not str or len(query) > 200
                or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset <= 10000):
            raise InvalidCatalogQuery('invalid_catalog_query')
        words = query.casefold().split()
        rows = [row for row, text in self._entries if all(word in text for word in words)]
        unresolved = [row['id'] for row, _ in self._entries
                      if row.get('unresolved_model_expressions')]
        return {'query': query, 'total': len(rows), 'offset': offset,
                'has_more': offset + limit < len(rows),
                'providers': copy.deepcopy(rows[offset:offset+limit]),
                'coverage_complete': False,
                'unresolved_provider_ids': unresolved,
                'search_status': ('static_matches_runtime_unverified' if rows else
                                  'no_static_match_runtime_coverage_unknown'),
                'upstream_commit': self.commit, 'scope': self.scope,
                'execution_policy': 'discovery_only_no_network_no_auto_install'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--query', default='')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    try:
        value = ProviderCatalog.builtin().search(args.query, args.limit, args.offset)
    except ValueError:
        parser.error('invalid catalogue query')
    print(json.dumps(value, ensure_ascii=False))


if __name__ == '__main__':
    main()
