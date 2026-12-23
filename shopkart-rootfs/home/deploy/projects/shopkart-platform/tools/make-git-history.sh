#!/usr/bin/env bash
# Builds a practice Git repository with realistic history from this monorepo:
#   - 3 authors, dated commits (Oct-Dec 2026), tags v2.3.1 v2.4.0 v2.4.1
#   - a secret committed and then "deleted"  (find it in history, purge it with git filter-repo)
#   - a regression introduced somewhere in 8 commits        (find it with git bisect run)
#   - branch feature/new-checkout that CONFLICTS with main  (resolve it)
#   - hotfix branch merged with --no-ff, a revert, a stray WIP branch
# Usage: tools/make-git-history.sh [target-dir]     (default: ~/git-lab/shopkart-platform)
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DST="${1:-$HOME/git-lab/shopkart-platform}"
[[ -e "$DST" ]] && { echo "target $DST exists - choose another dir"; exit 1; }
mkdir -p "$DST" && cd "$DST"
git init -q -b main
git config user.name "ShopKart Bot"; git config user.email "bot@shopkart.example"
SVC=apps/order-service/src/main/java/com/shopkart/order/service/OrderService.java

c() {  # c "<author>" "<date>" "<message>"
  local name="$1" date="$2" msg="$3"
  git add -A
  GIT_AUTHOR_NAME="$name" GIT_AUTHOR_EMAIL="$(echo "$name" | tr 'A-Z ' 'a-z.')@shopkart.example" \
  GIT_AUTHOR_DATE="$date" GIT_COMMITTER_DATE="$date" git commit -q -m "$msg"
}
cp_from() { for p in "$@"; do mkdir -p "$(dirname "$p")"; cp -R "$SRC/$p" "$p"; done; }

cp_from README.md .gitignore .gitattributes .editorconfig
cat > bisect-check.sh <<CHK
#!/usr/bin/env bash
# git bisect run ./bisect-check.sh   ->  exit 0 = good, 1 = bad, 125 = skip (file not there yet)
[ -f $SVC ] || exit 125
grep -q '"PAID"' $SVC
CHK
chmod +x bisect-check.sh;                                              c "Priya Sharma" "2026-10-01T09:12:00Z" "chore: initial commit"
cp_from apps/order-service;                                             c "Arjun Reddy"  "2026-10-02T11:40:00Z" "feat(order): spring boot order-service skeleton"
cp_from apps/catalog-service apps/payment-service;                     c "Arjun Reddy"  "2026-10-03T15:05:00Z" "feat: catalog (node) and payment (go) services"
cp_from apps/recommender apps/frontend;                                 c "Priya Sharma" "2026-10-06T10:00:00Z" "feat: recommender (flask) and react frontend"
mkdir -p config && printf 'AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\nAWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\nDB_PASSWORD=ChangeMe_prod_123\n' > config/prod.env
cp_from docker;                                                          c "Lokesh"       "2026-10-08T18:22:00Z" "build: docker compose + prod config"
git rm -q config/prod.env;                                               c "Lokesh"       "2026-10-08T18:31:00Z" "oops remove secrets"
git tag -a v2.3.1 -m "release 2.3.1" HEAD
cp_from k8s helm;                                                        c "Priya Sharma" "2026-10-15T09:30:00Z" "feat(k8s): manifests and helm chart"
cp_from terraform;                                                       c "Lokesh"       "2026-10-20T14:10:00Z" "infra: terraform vpc/rds/ecr/oidc"
cp_from ansible;                                                         c "Lokesh"       "2026-10-22T16:45:00Z" "infra: ansible roles"

# --- 8 small commits, one of them silently breaks order status (PAID -> PENDING)
for i in 1 2 3 4 5 6 7 8; do
  echo "// tuning step $i" >> "$SVC"
  [[ $i -eq 5 ]] && sed -i 's/"PAID"/"PENDING"/' "$SVC"
  c "Arjun Reddy" "2026-11-0${i}T10:0${i}:00Z" "perf(order): tuning step $i"
done
echo "// release candidate" >> "$SVC"
c "Arjun Reddy" "2026-11-10T09:00:00Z" "chore(order): release candidate"
git tag -a v2.4.0 -m "release 2.4.0 (broken: orders stay PENDING)" HEAD

# --- hotfix branch merged with --no-ff
git switch -q -c hotfix/order-status
sed -i 's/"PENDING"/"PAID"/' "$SVC";                                     c "Priya Sharma" "2026-12-10T16:20:00Z" "fix(order): restore PAID status"
git switch -q main
GIT_AUTHOR_DATE="2026-12-10T16:30:00Z" GIT_COMMITTER_DATE="2026-12-10T16:30:00Z" git merge -q --no-ff hotfix/order-status -m "Merge branch 'hotfix/order-status'"
git tag -a v2.4.1 -m "release 2.4.1" HEAD

# --- a commit that gets reverted
echo "feature.new-checkout=true" >> apps/order-service/src/main/resources/application.yml
c "Arjun Reddy" "2026-12-11T12:00:00Z" "feat: enable new checkout"
GIT_AUTHOR_DATE="2026-12-11T12:30:00Z" GIT_COMMITTER_DATE="2026-12-11T12:30:00Z" git revert --no-edit HEAD >/dev/null

# --- conflicting branches
git switch -q -c feature/new-checkout
sed -i 's/tracing.sampling.probability: 1.0/tracing.sampling.probability: 0.5/' apps/order-service/src/main/resources/application.yml
c "Arjun Reddy" "2026-12-12T10:00:00Z" "feat(checkout): sample 50% of traces"
git switch -q main
sed -i 's/tracing.sampling.probability: 1.0/tracing.sampling.probability: 0.05/' apps/order-service/src/main/resources/application.yml
cp_from observability Jenkinsfile jenkins .github argocd aws
c "Priya Sharma" "2026-12-13T09:00:00Z" "obs: 5% trace sampling, observability + ci/cd"

git switch -q -c wip/lokesh-experiments
echo "TODO: try karpenter consolidation" > NOTES.md;                     c "Lokesh"       "2026-12-15T22:00:00Z" "wip"
git switch -q main

cat <<MSG
Created $DST
  git log --oneline --graph --all --decorate
  git log -p --all -S 'AKIA'                   # find the leaked key
  git bisect start v2.4.0 v2.3.1 && git bisect run ./bisect-check.sh
  git merge feature/new-checkout               # -> CONFLICT in application.yml
MSG
