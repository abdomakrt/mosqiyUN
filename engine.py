# -*- coding: utf-8 -*-
"""
محرك التوزيع الذكي لخطباء الجمعة
يطبق خوارزمية التراجع (Backtracking Heuristic) وعدالة التناوب والدورات التلقائية المستمرة.
"""
import json
import random
from collections import deque
from datetime import date, datetime, timedelta
from models import db, Mosque, Khateb, Assignment, WeeklySchedule, get_friday_week_index


class DistributionEngine:
    """محرك التوزيع الذكي للخطباء على المساجد"""

    # أُزيلت أولوية التناوب الخاصة حتى يدخل الخطيب التناوبي في دورات الراحة كالخطيب الدائم
    ALTERNATE_PRIORITY_BONUS = 0
    APOLOGY_PRIORITY_BONUS = 20
    # أولوية أعلى من أقصى مجموع ممكن للراحات والتناوب والاعتذار (~172) وأقل من عقوبة الإنقاذ (1000)
    NO_REST_PRIORITY_BONUS = 250

    def __init__(self):
        pass

    def has_recent_uncompensated_apology(self, khateb, target_date):
        """
        فحص هل لدى الخطيب اعتذار سابق (اعتذار عن تكليف أو غياب مسبق) قبل التاريخ المستهدف
        ولم يخطب بعده حتى الآن، ليحصل على أولوية في جمعته القادمة.
        """
        if isinstance(target_date, str):
            target_date = datetime.strptime(target_date, '%Y-%m-%d').date()
        elif isinstance(target_date, datetime):
            target_date = target_date.date()

        last_apology = Assignment.query.filter(
            Assignment.khateb_id == khateb.id,
            Assignment.week_date < target_date,
            Assignment.status == 'apologized'
        ).order_by(Assignment.week_date.desc()).first()

        latest_apology_date = last_apology.week_date if last_apology else None

        for d_str in khateb.get_unavailable_dates():
            try:
                d_obj = datetime.strptime(d_str, '%Y-%m-%d').date()
            except ValueError:
                continue
            if d_obj < target_date:
                if latest_apology_date is None or d_obj > latest_apology_date:
                    latest_apology_date = d_obj

        if latest_apology_date is None:
            return False

        preached_after = Assignment.query.filter(
            Assignment.khateb_id == khateb.id,
            Assignment.week_date > latest_apology_date,
            Assignment.week_date < target_date,
            Assignment.status.in_(['confirmed', 'completed'])
        ).first()

        return preached_after is None

    def compute_urgency(self, khateb, target_date, visited_count=0):
        """
        حساب درجة أولوية الخطيب للخطبة في جمعة محددة:
        - الخطيب بالتناوب (جمعة وجمعة) يُعامل كالخطيب الدائم في حساب الراحة ليدخل في دورات الراحة مثله
        - الخطيب المستثنى من دورات الراحة يحصل على أولوية دائمة (+250) ليخطب كل جمعة
        - الخطيب الذي اعتذر سابقاً ولم يخطب بعد اعتذاره يحصل على أولوية أعلى (+20)
        - أولوية قصوى لمن ارتاح مؤخراً (+ cr * 12) لمنع استمراره في الراحة
        - موازنة الراحات في آخر 6 أسابيع موزّعة (+ recent_rests * 6) لمنع تكرر الراحة للخطيب الدائم قبل غيره
        - خصم لمن خطب متتالياً (- cp * 4) ليتناوب مع غيره في أخذ الراحة
        - موازنة تقدم الخطباء في الدورة بأثر لطيف (- (visited_count // 3)) لا يطغى على عدالة الراحات
        """
        cp, cr = self.compute_rest_stats(khateb.id, target_date)
        recent_rests = self.get_recent_rest_count(khateb.id, target_date)
        alt_bonus = self.ALTERNATE_PRIORITY_BONUS if khateb.availability_mode == 'alternate' else 0
        no_rest_bonus = self.NO_REST_PRIORITY_BONUS if khateb.skip_rest_rotation else 0
        apology_bonus = self.APOLOGY_PRIORITY_BONUS if self.has_recent_uncompensated_apology(khateb, target_date) else 0
        return (cr * 12) - (cp * 4) + (recent_rests * 6) + alt_bonus + no_rest_bonus + apology_bonus - (visited_count // 3)

    @staticmethod
    def get_current_friday():
        """الحصول على تاريخ الجمعة القادمة في المستقبل (لا يوزع في الماضي)"""
        today = date.today()
        days_ahead = 4 - today.weekday()  # الجمعة = 4
        if days_ahead <= 0:  # إذا كان اليوم جمعة أو مرّت، ننتقل للجمعة القادمة
            days_ahead += 7
        return today + timedelta(days=days_ahead)

    @staticmethod
    def get_next_friday(target_date):
        """الحصول على تاريخ الجمعة التي تلي تاريخاً معطى"""
        if isinstance(target_date, str):
            target_date = datetime.strptime(target_date, '%Y-%m-%d').date()
        return target_date + timedelta(days=7)

    @staticmethod
    def is_week_in_khateb_schedule(khateb, target_date):
        """هل تقع الجمعة ضمن جدول التوفر الدوري للخطيب (يتجاهل أسابيع إيقاف التناوب فقط)"""
        if khateb and khateb.availability_mode == 'alternate':
            week_idx = get_friday_week_index(target_date)
            offset = khateb.alternate_offset or 0
            return ((week_idx + offset) % 2) == 0
        return True

    @staticmethod
    def compute_rest_stats(khateb_id, target_date):
        """
        حساب إحصائيات الخطبة والراحة المتتالية للخطيب قبل التاريخ المستهدف
        يرجع: (consecutive_preach, consecutive_rest)
        مع تجاهل أسابيع إيقاف التناوب حتى يُعامل الخطيب التناوبي كالدائم تماماً في دورات الراحة.
        """
        if isinstance(target_date, str):
            target_date = datetime.strptime(target_date, '%Y-%m-%d').date()
        elif isinstance(target_date, datetime):
            target_date = target_date.date()

        khateb = db.session.get(Khateb, khateb_id)
        cur_date = target_date - timedelta(days=7)
        history = []
        steps = 0
        while len(history) < 8 and steps < 24:
            steps += 1
            if not DistributionEngine.is_week_in_khateb_schedule(khateb, cur_date):
                cur_date -= timedelta(days=7)
                continue
            a = Assignment.query.filter(
                Assignment.khateb_id == khateb_id,
                Assignment.week_date == cur_date,
                Assignment.status.in_(['confirmed', 'completed'])
            ).first()
            history.append(1 if a else 0)
            cur_date -= timedelta(days=7)

        consecutive_p = 0
        consecutive_r = 0
        for val in history:
            if val == 1:
                if consecutive_r == 0:
                    consecutive_p += 1
                else:
                    break
            else:
                if consecutive_p == 0:
                    consecutive_r += 1
                else:
                    break

        return consecutive_p, consecutive_r

    @staticmethod
    def get_recent_rest_count(khateb_id, target_date, window=6):
        """
        حساب عدد الأسابيع التي لم يخطب فيها الخطيب من آخر (window) أسابيع موزّعة فعلياً
        ضمن جدول توفره الدوري قبل التاريخ المستهدف، لتحقيق عدالة الراحات بين الدائم والتناوبي.
        """
        if isinstance(target_date, str):
            target_date = datetime.strptime(target_date, '%Y-%m-%d').date()
        elif isinstance(target_date, datetime):
            target_date = target_date.date()

        assign_weeks = {
            row[0] for row in db.session.query(Assignment.week_date).filter(
                Assignment.week_date < target_date,
                Assignment.status.in_(['confirmed', 'completed'])
            ).distinct().all()
        }
        sched_weeks = {
            row[0] for row in db.session.query(WeeklySchedule.week_date).filter(
                WeeklySchedule.week_date < target_date
            ).distinct().all()
        }
        khateb = db.session.get(Khateb, khateb_id)
        candidate_weeks = [
            w for w in sorted(assign_weeks | sched_weeks, reverse=True)
            if DistributionEngine.is_week_in_khateb_schedule(khateb, w)
        ]
        recent_weeks = candidate_weeks[:window]
        if not recent_weeks:
            return 0

        preached_weeks = {
            row[0] for row in db.session.query(Assignment.week_date).filter(
                Assignment.khateb_id == khateb_id,
                Assignment.week_date.in_(recent_weeks),
                Assignment.status.in_(['confirmed', 'completed'])
            ).all()
        }
        return sum(1 for w in recent_weeks if w not in preached_weeks)

    @staticmethod
    def get_previous_week_mosque(khateb_id, target_date):
        """معرفة المسجد الذي خطب فيه الشيخ الجمعة الماضية مباشرة لتفادي تكراره (شرط فاصل الدورات)"""
        prev_date = target_date - timedelta(days=7)
        a = Assignment.query.filter(
            Assignment.khateb_id == khateb_id,
            Assignment.week_date == prev_date,
            Assignment.status.in_(['confirmed', 'completed'])
        ).first()
        return a.mosque_id if a else None

    def get_unvisited_mosques_for_khateb(self, khateb, target_date=None, exclude_week_date=None, advance_cycle=True):
        """
        جلب المساجد المتاحة وغير المزارة للخطيب في دورته الحالية.
        إذا أتم الخطيب كل مساجده المسموحة، ينتقل تلقائياً إلى الدورة التالية (Auto-Cycling).
        """
        allowed = khateb.get_allowed_mosques()
        if not allowed:
            return []

        allowed_ids = set(m.id for m in allowed)
        visited_ids = set(khateb.get_visited_mosques_in_cycle(exclude_week_date=exclude_week_date))

        unvisited = allowed_ids - visited_ids

        # التحقق من إكمال الدورة: إذا زار جميع المساجد المسموحة له
        if len(unvisited) == 0:
            if advance_cycle:
                khateb.current_cycle += 1
                db.session.flush()
            # في الدورة الجديدة تصبح كل المساجد المسموحة متاحة من جديد
            unvisited = allowed_ids

        return sorted(list(unvisited))

    def _solve_week(self, target_friday, available_khatebs, mosques, exclude_week_date=None, advance_cycle=True):
        """
        حل مسألة مطابقة الخطباء المتاحين مع المساجد لجمعة محددة بأمثلية تامة (Min-Cost Max-Flow):
        1. تعظيم عدد المساجد المغطاة إلى أقصى حد ممكن رياضياً (لا مسجد شاغر ما دام هناك خطيب متاح).
        2. تعظيم مجموع درجات أولوية الخطباء المعينين (التناوب، الاعتذار، الراحة).
        3. تجنب تكرار مسجد الأسبوع الماضي (-50).
        4. عند الشحّ تُضاف حواف إنقاذ للخطيب الذي زار المسجد في دورته، بعقوبة كبيرة لا تُستخدم إلا
           إذا كان البديل ترك المسجد شاغراً؛ ويُسجّل تعيينه بـ cycle_number = 0 فيُستثنى من حساب الدورة.
        يرجع: (best_assignment_dict, eligible_khatebs)
        """
        self._fallback_pairs = set()
        candidate_map = {}
        fallback_map = {}
        urgency_map = {}
        prev_mosque_map = {}

        mosque_ids_set = {m.id for m in mosques}
        for khateb in available_khatebs:
            unvisited = self.get_unvisited_mosques_for_khateb(
                khateb,
                target_friday,
                exclude_week_date=exclude_week_date,
                advance_cycle=advance_cycle
            )
            unvisited = [mid for mid in unvisited if mid in mosque_ids_set]
            visited_set = set(khateb.get_visited_mosques_in_cycle(exclude_week_date=exclude_week_date))
            allowed_ids = {m.id for m in khateb.get_allowed_mosques()}
            if unvisited:
                candidate_map[khateb.id] = unvisited
            # حواف الإنقاذ تُفعّل فقط في التوزيع العادي، لا في فحوص التوافق أو إعادة بناء الاعتذار
            if advance_cycle:
                missed = (allowed_ids & mosque_ids_set) - set(unvisited)
                if missed:
                    fallback_map[khateb.id] = sorted(missed)
            if unvisited or fallback_map.get(khateb.id):
                visited_count = 0 if (allowed_ids and len(allowed_ids - visited_set) == 0) else len(visited_set)
                urgency_map[khateb.id] = self.compute_urgency(khateb, target_friday, visited_count=visited_count)
                prev_mosque_map[khateb.id] = self.get_previous_week_mosque(khateb.id, target_friday)

        eligible_khatebs = [
            k for k in available_khatebs
            if k.id in candidate_map or k.id in fallback_map
        ]
        if not eligible_khatebs:
            return {}, []

        union_mosques = sorted({
            mid for mids in list(candidate_map.values()) + list(fallback_map.values())
            for mid in mids if mid in mosque_ids_set
        })
        if not union_mosques:
            return {}, eligible_khatebs

        num_k = len(eligible_khatebs)
        num_m = len(union_mosques)
        src = 0
        snk = num_k + num_m + 1
        total_nodes = snk + 1

        mosque_to_node = {mid: (num_k + 1 + j) for j, mid in enumerate(union_mosques)}
        adj = [[] for _ in range(total_nodes)]

        def add_edge(u, v, cap, cost):
            adj[u].append([v, cap, cost, len(adj[v])])
            adj[v].append([u, 0, -cost, len(adj[u]) - 1])

        scale = 1000
        match_bonus = 1_000_000 * scale
        # عقوبة حواف الإنقاذ أكبر من أي فروق أولوية/تناوب، وأصغر من مكافأة التغطية،
        # فلا تُستخدم إلا لتغطية مسجد لم يجد خطيباً غير مزار في دورته.
        fallback_penalty = 1_000 * scale

        for i, k in enumerate(eligible_khatebs):
            k_node = 1 + i
            add_edge(src, k_node, 1, 0)
            prev_mid = prev_mosque_map.get(k.id)
            for mid in candidate_map.get(k.id, []):
                m_node = mosque_to_node.get(mid)
                if m_node is None:
                    continue
                penalty = 50 if mid == prev_mid else 0
                jitter = random.randint(0, 99)
                cost = -match_bonus - (urgency_map[k.id] - penalty) * scale + jitter
                add_edge(k_node, m_node, 1, cost)
            for mid in fallback_map.get(k.id, []):
                m_node = mosque_to_node.get(mid)
                if m_node is None:
                    continue
                penalty = 50 if mid == prev_mid else 0
                # لا نستهلك jitter عشوائياً هنا كي تبقى تسلسلية الاختيار في الوضع الطبيعي مطابقة لما قبل التعديل
                cost = -match_bonus + fallback_penalty - (urgency_map[k.id] - penalty) * scale
                add_edge(k_node, m_node, 1, cost)

        for mid, m_node in mosque_to_node.items():
            add_edge(m_node, snk, 1, 0)

        inf = 10**18
        while True:
            dist = [inf] * total_nodes
            parent_u = [-1] * total_nodes
            parent_e = [-1] * total_nodes
            in_queue = [False] * total_nodes

            dist[src] = 0
            q = deque([src])
            in_queue[src] = True

            while q:
                u = q.popleft()
                in_queue[u] = False
                du = dist[u]
                for idx, edge in enumerate(adj[u]):
                    v, cap, cost, _ = edge
                    if cap > 0 and du + cost < dist[v]:
                        dist[v] = du + cost
                        parent_u[v] = u
                        parent_e[v] = idx
                        if not in_queue[v]:
                            q.append(v)
                            in_queue[v] = True

            if dist[snk] >= 0:
                break

            curr = snk
            while curr != src:
                pu = parent_u[curr]
                pe = parent_e[curr]
                edge = adj[pu][pe]
                edge[1] -= 1
                adj[curr][edge[3]][1] += 1
                curr = pu

        best_assignment = {}
        for i, k in enumerate(eligible_khatebs):
            k_node = 1 + i
            for edge in adj[k_node]:
                v, cap, _, _ = edge
                if (num_k + 1) <= v <= (num_k + num_m) and cap == 0:
                    best_assignment[k.id] = union_mosques[v - (num_k + 1)]
                    break

        # التعيينات التي استخدمت حافة إنقاذ تُستثنى من حساب الدورة الحالية
        self._fallback_pairs = {
            (kid, mid) for kid, mid in best_assignment.items()
            if mid in fallback_map.get(kid, [])
        }
        return best_assignment, eligible_khatebs

    def distribute_for_week(self, target_friday):
        """
        توزيع الخطباء على المساجد لجمعة معينة بالخوارزمية الذكية والتناوب والاحتياط
        """
        if isinstance(target_friday, str):
            target_friday = datetime.strptime(target_friday, '%Y-%m-%d').date()

        # 1. إزالة أي تعيينات أو جدول سابق لنفس الجمعة (في حال إعادة التوزيع)
        existing_assignments = Assignment.query.filter_by(week_date=target_friday).all()
        for a in existing_assignments:
            db.session.delete(a)

        existing_sched = WeeklySchedule.query.filter_by(week_date=target_friday).first()
        if existing_sched:
            db.session.delete(existing_sched)
        db.session.flush()

        # 2. جلب المساجد والخطباء المتاحين
        mosques = Mosque.query.all()
        if not mosques:
            return False, "لا توجد مساجد مسجلة في النظام", [], []

        all_active_khatebs = Khateb.query.filter_by(is_active=1).all()
        if not all_active_khatebs:
            return False, "لا يوجد خطباء مفعلون في النظام", [], []

        for k in all_active_khatebs:
            db.session.expire(k, ['assignments'])

        # الفلترة حسب نمط التوفر وتواريخ الغياب المحددة
        available_khatebs = [k for k in all_active_khatebs if k.is_available_for_date(target_friday)]
        if not available_khatebs:
            return False, f"لا يوجد خطباء متاحون لجمعة {target_friday}", [], []

        # 3. تشغيل المحرك الذكي لإيجاد أفضل توزيع
        best_assignment, eligible_khatebs = self._solve_week(
            target_friday,
            available_khatebs,
            mosques,
            exclude_week_date=target_friday,
            advance_cycle=True
        )
        if not eligible_khatebs:
            return False, "تعذر التوزيع: لا توجد مساجد متوافقة للخطباء المتاحين", [], []

        if not best_assignment:
            return False, "لم يتم العثور على توزيع متوافق بدون تعارض", [], []

        # 4. حفظ التعيينات المنشأة
        assignments = []
        assigned_khateb_ids = set()

        for khateb_id, mosque_id in best_assignment.items():
            k_obj = db.session.get(Khateb, khateb_id)
            # حافة الإنقاذ تعني أن المسجد استُثني من دورة الخطيب الحالية؛ لا يُحتسب ضمنها
            cycle_number = (
                0 if (khateb_id, mosque_id) in self._fallback_pairs
                else k_obj.current_cycle
            )
            a = Assignment(
                khateb_id=khateb_id,
                mosque_id=mosque_id,
                week_date=target_friday,
                cycle_number=cycle_number,
                status='confirmed'
            )
            assignments.append(a)
            assigned_khateb_ids.add(khateb_id)

        db.session.add_all(assignments)

        # 5. تحديد الخطباء في راحة (جدول الخطباء الاحتياطي)
        reserve_khateb_ids = [k.id for k in available_khatebs if k.id not in assigned_khateb_ids]

        schedule = WeeklySchedule(
            week_date=target_friday,
            khateb_ids=json.dumps(list(assigned_khateb_ids)),
            reserve_khateb_ids=json.dumps(reserve_khateb_ids)
        )
        db.session.add(schedule)
        db.session.commit()

        # إرجاع كائنات الاحتياط للعرض المباشر
        reserve_khatebs = [k for k in available_khatebs if k.id in reserve_khateb_ids]
        return True, f"تم توزيع {len(assignments)} مسجداً بنجاح وتعيين {len(reserve_khatebs)} في قائمة الاحتياط", assignments, reserve_khatebs

    def apologize_and_reassign(self, assignment_id):
        """
        تسجيل اعتذار خطيب والبحث عن بديل من الاحتياط:
        - أولاً: محاولة التعويض المباشر (1-to-1) من قائمة الاحتياط المتاحة غير المعتذرة.
        - ثانياً: إذا تعذر التعويض المباشر (مثلاً لأن الاحتياط خطب في هذا المسجد مسبقاً)،
          تُعاد هيكلة وتوزيع الأسبوع كله من الصفر تلقائياً لتوظيف الاحتياط المتبقي مع استبعاد المعتذرين وغير المتاحين.
        """
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment:
            return False, "التعيين غير موجود", None

        assignment.status = 'apologized'
        db.session.flush()

        week_date = assignment.week_date
        mosque_id = assignment.mosque_id

        all_active = Khateb.query.filter_by(is_active=1).all()
        confirmed_assignments = Assignment.query.filter(
            Assignment.week_date == week_date,
            Assignment.status == 'confirmed'
        ).all()
        apologized_khateb_ids = set(
            a.khateb_id for a in Assignment.query.filter(
                Assignment.week_date == week_date,
                Assignment.status == 'apologized'
            ).all()
        )
        current_assigned_ids = set(a.khateb_id for a in confirmed_assignments)

        # 1. محاولة التعويض المباشر من الاحتياط غير المعين وغير المعتذر
        candidates = []
        for k in all_active:
            if (
                k.id != assignment.khateb_id
                and k.id not in current_assigned_ids
                and k.id not in apologized_khateb_ids
                and k.is_available_for_date(week_date)
            ):
                unvisited = self.get_unvisited_mosques_for_khateb(k, week_date, advance_cycle=False)
                if mosque_id in unvisited:
                    prev_mid = self.get_previous_week_mosque(k.id, week_date)
                    penalty = 50 if prev_mid == mosque_id else 0
                    urgency = self.compute_urgency(k, week_date) - penalty
                    candidates.append((urgency, k))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            replacement_khateb = candidates[0][1]
            self.get_unvisited_mosques_for_khateb(replacement_khateb, week_date, advance_cycle=True)

            new_assignment = Assignment(
                khateb_id=replacement_khateb.id,
                mosque_id=mosque_id,
                week_date=week_date,
                cycle_number=replacement_khateb.current_cycle,
                status='confirmed',
                replacement_for_id=assignment.id
            )
            db.session.add(new_assignment)

            sched = WeeklySchedule.query.filter_by(week_date=week_date).first()
            if sched:
                reserves = sched.get_reserve_khateb_ids()
                if replacement_khateb.id in reserves:
                    reserves.remove(replacement_khateb.id)
                    sched.reserve_khateb_ids = json.dumps(reserves)
                assigned = sched.get_khateb_ids()
                if assignment.khateb_id in assigned:
                    assigned.remove(assignment.khateb_id)
                if replacement_khateb.id not in assigned:
                    assigned.append(replacement_khateb.id)
                sched.khateb_ids = json.dumps(assigned)

            db.session.commit()
            return True, f"تم تسجيل الاعتذار وتعيين الشيخ {replacement_khateb.name} بديلاً بنجاح", replacement_khateb

        # 2. تعذر التعويض المباشر: تجربة إعادة بناء توزيع الأسبوع كله من الصفر تلقائياً
        available_for_rebuild = [
            k for k in all_active
            if k.id not in apologized_khateb_ids and k.is_available_for_date(week_date)
        ]
        mosques = Mosque.query.all()
        old_confirmed_count = len(confirmed_assignments)

        rebuilt_map, _ = self._solve_week(
            week_date,
            available_for_rebuild,
            mosques,
            exclude_week_date=week_date,
            advance_cycle=False
        )

        if rebuilt_map and len(rebuilt_map) > old_confirmed_count:
            # نجحت إعادة البناء في تغطية عدد أكبر من المساجد وتوزيع الاحتياط المتاح
            for old_a in confirmed_assignments:
                db.session.delete(old_a)
            db.session.flush()

            for k_obj in available_for_rebuild:
                db.session.expire(k_obj, ['assignments'])

            new_assignments = []
            assigned_khateb_ids = set()
            replacement_for_target = None

            for kid, mid in rebuilt_map.items():
                k_obj = db.session.get(Khateb, kid)
                self.get_unvisited_mosques_for_khateb(
                    k_obj,
                    week_date,
                    exclude_week_date=week_date,
                    advance_cycle=True
                )
                new_a = Assignment(
                    khateb_id=kid,
                    mosque_id=mid,
                    week_date=week_date,
                    cycle_number=k_obj.current_cycle,
                    status='confirmed',
                    replacement_for_id=assignment.id if mid == mosque_id else None
                )
                new_assignments.append(new_a)
                assigned_khateb_ids.add(kid)
                if mid == mosque_id:
                    replacement_for_target = k_obj

            db.session.add_all(new_assignments)

            reserve_khateb_ids = [k.id for k in available_for_rebuild if k.id not in assigned_khateb_ids]
            sched = WeeklySchedule.query.filter_by(week_date=week_date).first()
            if not sched:
                sched = WeeklySchedule(week_date=week_date)
                db.session.add(sched)
            sched.khateb_ids = json.dumps(list(assigned_khateb_ids))
            sched.reserve_khateb_ids = json.dumps(reserve_khateb_ids)

            db.session.commit()
            if replacement_for_target:
                return (
                    True,
                    f"تعذر التعويض المباشر لأن الاحتياط خطب في المسجد مسبقاً، فتمت إعادة بناء توزيع الأسبوع تلقائياً وتعيين الشيخ {replacement_for_target.name} بديلاً بنجاح",
                    replacement_for_target
                )
            return True, "تم تسجيل الاعتذار وإعادة بناء توزيع الأسبوع تلقائياً بنجاح", None

        # 3. لم يتوفر بديل لا بالتعويض المباشر ولا بإعادة البناء
        sched = WeeklySchedule.query.filter_by(week_date=week_date).first()
        if sched:
            assigned = sched.get_khateb_ids()
            if assignment.khateb_id in assigned:
                assigned.remove(assignment.khateb_id)
                sched.khateb_ids = json.dumps(assigned)

        db.session.commit()
        return True, "تم تسجيل الاعتذار، ولم يتوفر خطيب بديل متاح متوافق حالياً", None

    def undo_apology(self, assignment_id):
        """تراجع الخطيب عن الاعتذار إذا لم يكن قد تم تعيين بديل مكانه"""
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment or assignment.status != 'apologized':
            return False, "التعيين غير صالح للتراجع"

        # فحص هل تم تعيين بديل لنفس المسجد والتاريخ
        active_replacement = Assignment.query.filter_by(
            mosque_id=assignment.mosque_id,
            week_date=assignment.week_date,
            status='confirmed'
        ).first()

        if active_replacement and active_replacement.id != assignment.id:
            return False, "لا يمكن التراجع، تم تعيين خطيب بديل للمسجد بالفعل"

        assignment.status = 'confirmed'
        sched = WeeklySchedule.query.filter_by(week_date=assignment.week_date).first()
        if sched:
            assigned = sched.get_khateb_ids()
            if assignment.khateb_id not in assigned:
                assigned.append(assignment.khateb_id)
                sched.khateb_ids = json.dumps(assigned)
        db.session.commit()
        return True, "تم التراجع عن الاعتذار وتأكيد التعيين بنجاح"

    def is_khateb_compatible_for_mosque(self, khateb, mosque_id, week_date):
        """
        التحقق الصارم من توافق خطيب مع مسجد في جمعة محددة:
        1. مفعّل ومتاح في التاريخ (حسب التناوب وجمعات الغياب).
        2. لم يعتذر في هذه الجمعة.
        3. المسجد ضمن مساجده المسموحة (غير مستثنى) ولم يزره في دورته الحالية.
        """
        if not khateb or khateb.is_active != 1:
            return False
        if not khateb.is_available_for_date(week_date):
            return False

        apologized = Assignment.query.filter_by(
            khateb_id=khateb.id,
            week_date=week_date,
            status='apologized'
        ).first()
        if apologized:
            return False

        unvisited = self.get_unvisited_mosques_for_khateb(
            khateb,
            week_date,
            exclude_week_date=week_date,
            advance_cycle=False
        )
        return mosque_id in unvisited

    def get_compatible_reserves_for_mosque(self, mosque_id, week_date, exclude_khateb_id=None):
        """جلب الخطباء غير المعينين (الاحتياط) المتوافقين تماماً مع مسجد في جمعة محددة"""
        confirmed_same_week = Assignment.query.filter_by(
            week_date=week_date,
            status='confirmed'
        ).all()
        assigned_khateb_ids = {a.khateb_id for a in confirmed_same_week}

        reserve_candidates = []
        all_active = Khateb.query.filter_by(is_active=1).order_by(Khateb.name.asc()).all()
        for k in all_active:
            if k.id == exclude_khateb_id or k.id in assigned_khateb_ids:
                continue
            if self.is_khateb_compatible_for_mosque(k, mosque_id, week_date):
                prev_mid = self.get_previous_week_mosque(k.id, week_date)
                reserve_candidates.append({
                    'khateb_id': k.id,
                    'khateb_name': k.name,
                    'availability_mode': k.availability_mode,
                    'current_cycle': k.current_cycle,
                    'urgency': self.compute_urgency(k, week_date),
                    'repeated_last_week': (prev_mid == mosque_id),
                })

        reserve_candidates.sort(key=lambda item: (1 if item['repeated_last_week'] else 0, -item['urgency'], item['khateb_name']))
        return reserve_candidates

    def get_compatible_swap_options(self, assignment_id):
        """
        جلب كافة خيارات الاستبدال والتبديل المتوافقة فقط لتعيين محدد في جدول الأسبوع:
        - reserve_candidates: خطباء غير معينين (احتياط متاح) متوافقون تماماً مع هذا المسجد.
        - swap_candidates: تعيينات مؤكدة أخرى يمكن التبديل معها بحيث يكون الطرفان متوافقين.
        """
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment or assignment.status not in ('confirmed', 'apologized'):
            return {'reserve_candidates': [], 'swap_candidates': []}

        week_date = assignment.week_date
        mosque_id = assignment.mosque_id
        current_khateb = assignment.khateb

        confirmed_same_week = Assignment.query.filter_by(
            week_date=week_date,
            status='confirmed'
        ).all()

        reserve_candidates = self.get_compatible_reserves_for_mosque(
            mosque_id, week_date, exclude_khateb_id=assignment.khateb_id
        )

        # 2. خيارات التبديل الثنائي المتوافق (فقط إذا كان التعيين الحالي مؤكداً)
        swap_candidates = []
        if assignment.status == 'confirmed' and current_khateb:
            for other in confirmed_same_week:
                if other.id == assignment.id:
                    continue
                other_k = other.khateb
                if (
                    self.is_khateb_compatible_for_mosque(other_k, mosque_id, week_date)
                    and self.is_khateb_compatible_for_mosque(current_khateb, other.mosque_id, week_date)
                ):
                    prev_other = self.get_previous_week_mosque(other_k.id, week_date)
                    prev_curr = self.get_previous_week_mosque(current_khateb.id, week_date)
                    swap_candidates.append({
                        'assignment_id': other.id,
                        'khateb_id': other_k.id,
                        'khateb_name': other_k.name,
                        'mosque_id': other.mosque_id,
                        'mosque_name': other.mosque.name if other.mosque else '',
                        'repeated_last_week': (prev_other == mosque_id or prev_curr == other.mosque_id),
                    })

        swap_candidates.sort(key=lambda item: (1 if item['repeated_last_week'] else 0, item['mosque_name']))

        return {
            'reserve_candidates': reserve_candidates,
            'swap_candidates': swap_candidates,
        }

    def manual_replace_or_swap(self, assignment_id, target_type, target_id):
        """
        تنفيذ استبدال أو تبديل يدوي مقيّد بالخيارات المتوافقة فقط مع الحفاظ على قيود قاعدة البيانات والدورات.
        target_type: 'reserve' (target_id = khateb_id) أو 'swap' (target_id = other_assignment_id)
        """
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment or assignment.status not in ('confirmed', 'apologized'):
            return False, "التعيين المستهدف غير صالح للتعديل"

        week_date = assignment.week_date
        mosque_id = assignment.mosque_id

        if target_type == 'reserve':
            new_k = db.session.get(Khateb, int(target_id))
            if not new_k:
                return False, "الخطيب المختار غير موجود"

            already_assigned = Assignment.query.filter_by(
                khateb_id=new_k.id,
                week_date=week_date,
                status='confirmed'
            ).first()
            if already_assigned:
                return False, "هذا الخطيب معيّن بالفعل في مسجد آخر بهذه الجمعة؛ استخدم التبديل الثنائي"

            if not self.is_khateb_compatible_for_mosque(new_k, mosque_id, week_date):
                return False, f"الشيخ {new_k.name} غير متوافق مع هذا المسجد أو غير متاح في هذه الجمعة"

            old_khateb = assignment.khateb
            old_status = assignment.status
            replacement_for_id = assignment.id if old_status == 'apologized' else None

            if old_status == 'confirmed':
                # إزالة التعيين الإداري السابق دون وسمه كاعتذار
                db.session.delete(assignment)
                db.session.flush()
            else:
                # إذا كان المسجد شاغراً بسبب اعتذار سابق، يجب ألا يوجد تعيين مؤكد عليه بالفعل
                existing_confirmed = Assignment.query.filter_by(
                    mosque_id=mosque_id,
                    week_date=week_date,
                    status='confirmed'
                ).first()
                if existing_confirmed:
                    return False, "تم تغطية هذا المسجد بالفعل بتعيين مؤكد"

            db.session.expire(new_k, ['assignments'])
            self.get_unvisited_mosques_for_khateb(
                new_k,
                week_date,
                exclude_week_date=week_date,
                advance_cycle=True
            )

            new_assign = Assignment(
                khateb_id=new_k.id,
                mosque_id=mosque_id,
                week_date=week_date,
                cycle_number=new_k.current_cycle,
                status='confirmed',
                replacement_for_id=replacement_for_id
            )
            db.session.add(new_assign)

            sched = WeeklySchedule.query.filter_by(week_date=week_date).first()
            if sched:
                assigned_ids = sched.get_khateb_ids()
                reserve_ids = sched.get_reserve_khateb_ids()

                if old_status == 'confirmed' and old_khateb:
                    if old_khateb.id in assigned_ids:
                        assigned_ids.remove(old_khateb.id)
                    if old_khateb.is_active == 1 and old_khateb.is_available_for_date(week_date):
                        if old_khateb.id not in reserve_ids:
                            reserve_ids.append(old_khateb.id)

                if new_k.id in reserve_ids:
                    reserve_ids.remove(new_k.id)
                if new_k.id not in assigned_ids:
                    assigned_ids.append(new_k.id)

                sched.khateb_ids = json.dumps(assigned_ids)
                sched.reserve_khateb_ids = json.dumps(reserve_ids)

            db.session.commit()
            return True, f"تم تبديل الخطيب وتعيين الشيخ {new_k.name} بنجاح"

        elif target_type == 'swap':
            if assignment.status != 'confirmed':
                return False, "لا يمكن التبديل الثنائي إلا بين تعيينين مؤكدين"

            other = db.session.get(Assignment, int(target_id))
            if not other or other.status != 'confirmed' or other.week_date != week_date or other.id == assignment.id:
                return False, "التعيين المقابل غير صالح للتبديل"

            k1 = assignment.khateb
            k2 = other.khateb
            m1 = assignment.mosque_id
            m2 = other.mosque_id

            if not (
                self.is_khateb_compatible_for_mosque(k2, m1, week_date)
                and self.is_khateb_compatible_for_mosque(k1, m2, week_date)
            ):
                return False, "التبديل غير مسموح لأن أحد الخطيبين غير متوافق مع المسجد الآخر في دورته الحالية"

            # فك قيد التفرد الجزئي مؤقتاً عبر حذف السجلين داخل نفس المعاملة ثم إعادة إنشائهما
            db.session.delete(assignment)
            db.session.delete(other)
            db.session.flush()

            db.session.expire(k1, ['assignments'])
            db.session.expire(k2, ['assignments'])
            self.get_unvisited_mosques_for_khateb(k1, week_date, exclude_week_date=week_date, advance_cycle=True)
            self.get_unvisited_mosques_for_khateb(k2, week_date, exclude_week_date=week_date, advance_cycle=True)

            new_a1 = Assignment(
                khateb_id=k2.id,
                mosque_id=m1,
                week_date=week_date,
                cycle_number=k2.current_cycle,
                status='confirmed'
            )
            new_a2 = Assignment(
                khateb_id=k1.id,
                mosque_id=m2,
                week_date=week_date,
                cycle_number=k1.current_cycle,
                status='confirmed'
            )
            db.session.add_all([new_a1, new_a2])
            db.session.commit()
            return True, f"تم التبديل الثنائي المتوافق بين الشيخ {k1.name} والشيخ {k2.name} بنجاح"

        return False, "نوع التبديل غير معروف"

    def manual_assign_to_unassigned_mosque(self, mosque_id, week_date, khateb_id):
        """تعيين خطيب متوافق يدوياً لمسجد شاغر (غير معين) في جدول أسبوع محدد"""
        if isinstance(week_date, str):
            week_date = datetime.strptime(week_date, '%Y-%m-%d').date()

        mosque = db.session.get(Mosque, int(mosque_id))
        khateb = db.session.get(Khateb, int(khateb_id))
        if not mosque or not khateb:
            return False, "المسجد أو الخطيب غير موجود"

        existing_mosque = Assignment.query.filter_by(
            mosque_id=mosque.id,
            week_date=week_date,
            status='confirmed'
        ).first()
        if existing_mosque:
            return False, "هذا المسجد معيّن بالفعل؛ استخدم التبديل من صف المسجد"

        existing_khateb = Assignment.query.filter_by(
            khateb_id=khateb.id,
            week_date=week_date,
            status='confirmed'
        ).first()
        if existing_khateb:
            return False, "هذا الخطيب معيّن بالفعل في مسجد آخر بهذه الجمعة"

        if not self.is_khateb_compatible_for_mosque(khateb, mosque.id, week_date):
            return False, f"الشيخ {khateb.name} غير متوافق مع مسجد {mosque.name} أو غير متاح في هذه الجمعة"

        db.session.expire(khateb, ['assignments'])
        self.get_unvisited_mosques_for_khateb(
            khateb,
            week_date,
            exclude_week_date=week_date,
            advance_cycle=True
        )

        new_assign = Assignment(
            khateb_id=khateb.id,
            mosque_id=mosque.id,
            week_date=week_date,
            cycle_number=khateb.current_cycle,
            status='confirmed'
        )
        db.session.add(new_assign)

        sched = WeeklySchedule.query.filter_by(week_date=week_date).first()
        if sched:
            assigned_ids = sched.get_khateb_ids()
            reserve_ids = sched.get_reserve_khateb_ids()
            if khateb.id in reserve_ids:
                reserve_ids.remove(khateb.id)
            if khateb.id not in assigned_ids:
                assigned_ids.append(khateb.id)
            sched.khateb_ids = json.dumps(assigned_ids)
            sched.reserve_khateb_ids = json.dumps(reserve_ids)

        db.session.commit()
        return True, f"تم تعيين الشيخ {khateb.name} في {mosque.name} بنجاح"
