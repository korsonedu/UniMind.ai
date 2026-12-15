"""Short-lived reading progress, scoped by the owning request and its source versions."""
from functools import cached_property

from django.core.cache import cache


class FileTaskProgress:
    def __init__(self, key, workbench, ttl):
        self.key = key + ':reading'
        self.ttl = ttl
        self.workbench = workbench
        self.reads = cache.get(self.key) or {}
        self.local_reads = set()

    @cached_property
    def chunks(self):
        return {chunk.pk: chunk for chunk in self.workbench.chunks}

    def observe(self, name, arguments, result):
        """Count a chunk once, with one upgrade from a search hit to a full read."""
        path = arguments.get('path', '')
        if name == 'project_file' and path.lower().endswith(('.md', '.txt')):
            # Local text is mutable. Never replay it across attempts.
            page = (path, result.get('revision'), arguments.get('offset', 0))
            if not result.get('content') or not isinstance(page[1], str) or page in self.local_reads:
                return False
            self.local_reads.add(page)
            return True
        search = name == 'search_workbench_sources'
        changed = False
        for row in result.get('chunks', ()):
            pk = row['citation']['chunk_id']
            if pk in self.reads and (search or self.reads[pk][0]):
                continue
            chunk = self.chunks[pk]
            start = chunk.content.find(row['content']) if search else 0
            self.reads.pop(pk, None)
            self.reads[pk] = (not search, max(0, start))
            changed = True
        return changed

    def checkpoint(self):
        if self.reads:
            cache.set(self.key, self.reads, timeout=self.ttl)

    def context(self):
        if not self.reads:
            return {}
        coverage = {}
        for source, chunks in self.workbench.chunks_by_source.items():
            unread = [c.chunk_index for c in chunks if not self.reads.get(c.pk, (False,))[0]]
            coverage[self.workbench.aliases[source]] = {
                'total': len(chunks), 'read': len(chunks) - len(unread),
                'next_unread': unread[0] if unread else None,
            }
        excerpts = []
        for pk, (_, start) in list(self.reads.items())[-48:]:
            if chunk := self.chunks.get(pk):
                row = self.workbench._excerpt(chunk, for_tool=True)
                excerpts.append({'marker': row['marker'], 'content': chunk.content[start:start + 480],
                                 'source_title': row['citation']['source_title'], 'locator': chunk.locator_label})
        return {'source_progress': coverage, 'verified_source_excerpts': excerpts}
