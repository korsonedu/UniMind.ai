"""Short-lived reading progress, scoped by the owning request and its source versions."""
import re
from collections import Counter
from functools import cached_property

from django.core.cache import cache


class FileTaskProgress:
    def __init__(self, key, workbench, ttl):
        self.key = key + ':reading'
        self.ttl = ttl
        self.workbench = workbench
        snapshot = cache.get(self.key) or {}
        self.reads = snapshot.get('reads', snapshot)
        self.searches = snapshot.get('searches', {})
        self.local_reads = set()

    @cached_property
    def chunks(self):
        return {chunk.pk: chunk for chunk in self.workbench.chunks}

    def _search(self, arguments, result):
        """Keep literal anchors per question. A ranked candidate alone cannot renew the budget."""
        query = ' '.join(arguments['query'].split())
        source = arguments.get('source_id', '')
        if source:
            source = self.workbench.aliases[self.workbench.source_ids[source]]
        item = arguments.get('item') or query[:80]
        key = (source, item)
        record = self.searches.pop(key, {'queries': [], 'anchors': []})
        self.searches[key] = record
        terms = list(dict.fromkeys(query.split()))
        best = self._focus(terms, result['chunks'])
        advanced = False
        if best:
            _, offset, row = best
            pk = row['citation']['chunk_id']
            chunk = self.chunks[pk]
            start = chunk.content.index(row['content']) + offset
            anchor = (pk, start)
            if anchor not in record['anchors']:
                advanced = not any(anchor in other['anchors'] for other in self.searches.values())
                record['anchors'].append(anchor)
                self.reads.setdefault(pk, (False, start))
        repeated = query in record['queries']
        if not repeated:
            record['queries'].append(query)
        result['search_item'] = self._summary(key, record)
        result['lookup_term'] = terms[0]
        result['literal_hit'] = bool(best)
        if repeated or (not best and len(record['queries']) > 1):
            result['candidate_markers'] = [row['marker'] for row in result['chunks']]
            result['repeat'] = repeated
        return advanced

    @staticmethod
    def _focus(terms, rows):
        # A hard line wrap in extracted text may split a keyword.
        patterns = [re.compile(r'\s*'.join(map(re.escape, term)), re.I) for term in terms]
        # Keep the densest window containing the lookup term, even if its first occurrence is unrelated.
        best = None
        for row in rows:
            hits = sorted((m.start(), m.end(), i) for i, pattern in enumerate(patterns)
                          for m in pattern.finditer(row['content']))
            counts = Counter()
            left = 0
            for start, end, i in hits:
                counts[i] += 1
                while end - hits[left][0] > 480 and hits[left][0] < start:
                    term = hits[left][2]
                    counts[term] -= 1
                    if not counts[term]:
                        del counts[term]
                    left += 1
                if 0 in counts and (best is None or len(counts) > best[0]):
                    best = len(counts), max(0, hits[left][0] - 180, end - 480), row
        return best

    def _summary(self, key, record):
        markers = []
        for pk, _ in record['anchors'][-3:]:
            if chunk := self.chunks.get(pk):
                markers.append(f'[{self.workbench.aliases[chunk.source_id]}#C{chunk.chunk_index}]')
        return {'source': key[0], 'item': key[1], 'queries': [q[:100] for q in record['queries'][-3:]],
                'markers': markers, 'unresolved': not markers and len(record['queries']) > 1}

    def observe(self, name, arguments, result):
        path = arguments.get('path', '')
        if name == 'project_file' and path.lower().endswith(('.md', '.txt')):
            # Local text is mutable. Never replay it across attempts.
            page = (path, result.get('revision'), arguments.get('offset', 0))
            if not result.get('content') or not isinstance(page[1], str) or page in self.local_reads:
                return False
            self.local_reads.add(page)
            return True
        if name == 'search_workbench_sources':
            return self._search(arguments, result)
        changed = False
        for row in result.get('chunks', ()):
            pk = row['citation']['chunk_id']
            if pk in self.reads and self.reads[pk][0]:
                continue
            start = self.reads.get(pk, (False, 0))[1]
            self.reads.pop(pk, None)
            self.reads[pk] = (True, start)
            changed = True
        return changed

    def checkpoint(self):
        if self.reads or self.searches:
            cache.set(self.key, {'reads': self.reads, 'searches': self.searches}, timeout=self.ttl)

    def context(self):
        if not self.reads and not self.searches:
            return {}
        coverage = {}
        for source, chunks in self.workbench.chunks_by_source.items():
            unread = [c.chunk_index for c in chunks if not self.reads.get(c.pk, (False,))[0]]
            coverage[self.workbench.aliases[source]] = {
                'total': len(chunks), 'read': len(chunks) - len(unread),
                'next_unread': unread[0] if unread else None,
            }
        excerpts = []
        items = list(self.searches.items())[-24:]
        anchors = [(pk, start) for pk, (_, start) in self.reads.items()]
        # Rehydrate from the current authorized text. Prioritize one focus per item over incidental reads.
        anchors.extend(record['anchors'][-1] for _, record in items if record['anchors'])
        for pk, start in list(dict.fromkeys(reversed(anchors)))[:48]:
            if chunk := self.chunks.get(pk):
                row = self.workbench._excerpt(chunk, for_tool=True)
                excerpts.append({'marker': row['marker'], 'content': chunk.content[start:start + 480],
                                 'source_title': row['citation']['source_title'], 'locator': chunk.locator_label})
        return {'source_progress': coverage, 'verified_source_excerpts': excerpts,
                'search_items': [self._summary(key, record) for key, record in items]}
