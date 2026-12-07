from collections import defaultdict
from django.core.cache import cache
from django.db.models import Count
from rest_framework import generics
from rest_framework.response import Response
from quizzes.models import KnowledgePoint, KnowledgePointAnnotation
from core.utils import apply_institution_filter, get_content_institution_id, get_content_institution
from quizzes.serializers import KnowledgePointSerializer
from users.permissions import IsAdminWriteMemberRead, IsAdmin, is_platform_admin


def _build_annotation_map(user):
    rows = KnowledgePointAnnotation.objects.filter(user=user).only(
        "knowledge_point_id", "mastery_level", "priority", "confidence_score", "tags", "updated_at"
    )
    return {row.knowledge_point_id: row for row in rows}


KNOWLEDGE_TREE_CACHE_TIMEOUT = 3600


def _invalidate_tree_cache(instance=None):
    """清除知识树缓存。instance 为 KnowledgePoint 时按机构精准清除，为 None 时清除全局。"""
    if instance is not None:
        if instance.institution_id:
            cache.delete(f"knowledge_tree:ids:inst:{instance.institution_id}")
        else:
            cache.delete("knowledge_tree:ids:global")
    else:
        cache.delete("knowledge_tree:ids:global")


class KnowledgePointListView(generics.ListCreateAPIView):
    # 只返回 parent__isnull=True 的顶层，序列化器会通过 children 把下面所有的全拉出来。
    queryset = KnowledgePoint.objects.filter(parent__isnull=True).prefetch_related('children').order_by('order', 'id')
    serializer_class = KnowledgePointSerializer
    permission_classes = [IsAdminWriteMemberRead]

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        if self.request.method in ('POST', 'PUT', 'PATCH'):
            serializer.fields['parent'].queryset = apply_institution_filter(
                KnowledgePoint.objects.all(), self.request.user, self.request)
            serializer.fields['institution'].read_only = True
        return serializer

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdmin()]
        return [IsAdminWriteMemberRead()]

    def _get_tree_cache_key(self, user):
        institution_id = get_content_institution_id(user)
        return f"knowledge_tree:ids:inst:{institution_id}" if institution_id else "knowledge_tree:ids:global"

    def get_queryset(self):
        qs = apply_institution_filter(super().get_queryset(), self.request.user, self.request)
        cache_key = self._get_tree_cache_key(self.request.user)
        cached_ids = cache.get(cache_key)
        if cached_ids is None:
            cached_ids = list(qs.values_list('id', flat=True))
            cache.set(cache_key, cached_ids, KNOWLEDGE_TREE_CACHE_TIMEOUT)
        qs = qs.filter(id__in=cached_ids)
        subject = self.request.query_params.get('subject')
        if subject:
            qs = qs.filter(subject=subject)
        return qs

    def list(self, request, *args, **kwargs):
        root_ids = list(self.filter_queryset(self.get_queryset()).values_list('id', flat=True))
        if not root_ids:
            return Response([])

        nodes = list(
            apply_institution_filter(KnowledgePoint.objects.all(), request.user, request)
            .annotate(_questions_count=Count('questions'))
            .order_by('order', 'id')
        )
        children_by_parent = defaultdict(list)
        for node in nodes:
            children_by_parent[node.parent_id].append(node)
        for node in nodes:
            node._tree_children = children_by_parent.get(node.id, [])

        by_id = {node.id: node for node in nodes}
        roots = [by_id[root_id] for root_id in root_ids if root_id in by_id]
        serializer = self.get_serializer(roots, many=True)
        return Response(serializer.data)

    def perform_create(self, serializer):
        user = self.request.user
        institution = get_content_institution(self.request.user)
        serializer.save(institution=institution)
        _invalidate_tree_cache(serializer.instance)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.user.is_authenticated:
            context["annotation_map"] = _build_annotation_map(self.request.user)
        return context


class KnowledgePointDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = KnowledgePoint.objects.all()
    serializer_class = KnowledgePointSerializer
    permission_classes = [IsAdminWriteMemberRead]

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        if self.request.method in ('POST', 'PUT', 'PATCH'):
            serializer.fields['parent'].queryset = apply_institution_filter(
                KnowledgePoint.objects.all(), self.request.user, self.request)
            serializer.fields['institution'].read_only = True
        return serializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not user.is_authenticated:
            return qs.none()
        return apply_institution_filter(qs, user, self.request)

    def perform_update(self, serializer):
        user = self.request.user
        institution = get_content_institution(self.request.user)
        serializer.save(institution=institution)
        _invalidate_tree_cache(serializer.instance)

    def perform_destroy(self, instance):
        _invalidate_tree_cache(instance)
        instance.delete()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.user.is_authenticated:
            context["annotation_map"] = _build_annotation_map(self.request.user)
        return context
