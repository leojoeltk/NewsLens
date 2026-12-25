-- NewsLens Supabase PostgreSQL schema and Row Level Security (RLS) policies
-- Run in Supabase SQL Editor or via `supabase db push`

create extension if not exists "pgcrypto";

-- Optional per-user preferences (such as self-declared content setting)
create table if not exists public.user_profiles (
    user_id uuid primary key references auth.users(id) on delete cascade,
    age_mode text not null default 'minor' check (age_mode in ('minor', 'adult')),
    updated_at timestamptz not null default now()
);

-- Saved article analyses scoped to authenticated user
create table if not exists public.analyses (
    id bigserial primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    title text not null,
    source_url text default '',
    source_name text not null default 'Pasted text',
    author text default '',
    published_at text default '',
    article_text text not null,
    summary text not null,
    summary_method text not null default 'extractive',
    tone text not null check (tone in ('Neutral', 'Supportive', 'Critical', 'Unavailable')),
    tone_strength double precision not null default 0,
    tone_confidence double precision,
    tone_method text not null default 'textblob',
    trust_score integer not null check (trust_score >= 0 and trust_score <= 100),
    trust_details jsonb not null default '[]'::jsonb,
    language text not null default 'Unavailable',
    language_code text not null default 'unknown',
    language_supported boolean not null default false,
    reading_minutes integer not null default 1,
    reading_complexity jsonb not null default '{}'::jsonb,
    key_points jsonb not null default '[]'::jsonb,
    keywords jsonb not null default '[]'::jsonb,
    entities jsonb not null default '{}'::jsonb,
    claims jsonb not null default '[]'::jsonb,
    timeline jsonb not null default '[]'::jsonb,
    highlights jsonb not null default '[]'::jsonb,
    tone_evidence jsonb not null default '{}'::jsonb,
    sensitive_terms jsonb not null default '[]'::jsonb,
    favorite boolean not null default false,
    created_at timestamptz not null default now()
);

create index if not exists idx_analyses_user_created
    on public.analyses (user_id, id desc);

-- Saved multi-source comparisons (2-5 articles)
create table if not exists public.comparisons (
    id bigserial primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    title text not null,
    analysis_ids jsonb not null default '[]'::jsonb,
    report jsonb not null default '{}'::jsonb,
    contains_sensitive boolean not null default false,
    created_at timestamptz not null default now()
);

create index if not exists idx_comparisons_user_created
    on public.comparisons (user_id, id desc);

-- User feedback and incorrect-AI-result reports
create table if not exists public.feedback (
    id bigserial primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    analysis_id bigint not null references public.analyses(id) on delete cascade,
    kind text not null check (kind in (
        'helpful', 'not_helpful', 'incorrect_summary', 'incorrect_tone',
        'incorrect_entities', 'incorrect_trust', 'incorrect_comparison', 'other'
    )),
    note text default '',
    created_at timestamptz not null default now()
);

create index if not exists idx_feedback_user_analysis
    on public.feedback (user_id, analysis_id);

-- ============================================================================
-- Row Level Security (RLS)
-- ============================================================================

alter table public.user_profiles enable row level security;
alter table public.analyses enable row level security;
alter table public.comparisons enable row level security;
alter table public.feedback enable row level security;

-- user_profiles policies
drop policy if exists "Users read own profile" on public.user_profiles;
create policy "Users read own profile"
    on public.user_profiles for select
    using (auth.uid() = user_id);

drop policy if exists "Users insert own profile" on public.user_profiles;
create policy "Users insert own profile"
    on public.user_profiles for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users update own profile" on public.user_profiles;
create policy "Users update own profile"
    on public.user_profiles for update
    using (auth.uid() = user_id)
    with check (auth.uid() = user_id);

-- analyses policies
drop policy if exists "Users read own analyses" on public.analyses;
create policy "Users read own analyses"
    on public.analyses for select
    using (auth.uid() = user_id);

drop policy if exists "Users insert own analyses" on public.analyses;
create policy "Users insert own analyses"
    on public.analyses for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users update own analyses" on public.analyses;
create policy "Users update own analyses"
    on public.analyses for update
    using (auth.uid() = user_id)
    with check (auth.uid() = user_id);

drop policy if exists "Users delete own analyses" on public.analyses;
create policy "Users delete own analyses"
    on public.analyses for delete
    using (auth.uid() = user_id);

-- comparisons policies
drop policy if exists "Users read own comparisons" on public.comparisons;
create policy "Users read own comparisons"
    on public.comparisons for select
    using (auth.uid() = user_id);

drop policy if exists "Users insert own comparisons" on public.comparisons;
create policy "Users insert own comparisons"
    on public.comparisons for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users delete own comparisons" on public.comparisons;
create policy "Users delete own comparisons"
    on public.comparisons for delete
    using (auth.uid() = user_id);

-- feedback policies
drop policy if exists "Users read own feedback" on public.feedback;
create policy "Users read own feedback"
    on public.feedback for select
    using (auth.uid() = user_id);

drop policy if exists "Users insert own feedback" on public.feedback;
create policy "Users insert own feedback"
    on public.feedback for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users delete own feedback" on public.feedback;
create policy "Users delete own feedback"
    on public.feedback for delete
    using (auth.uid() = user_id);
