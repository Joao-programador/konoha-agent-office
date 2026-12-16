# Konoha Agent Office (Rule)

Os hooks de ciclo de vida do plugin já atualizam o escritório automaticamente a cada passo de ferramenta, sem custo de tokens.

Use a tool `office_update` **apenas** em marcos narrativos de alto nível quando não houver edição recente em disco (máximo 1 chamada por marco):
- Início de planejamento ou pesquisa longa (`state: "working"`, ex.: `"Desenhando arquitetura"`, `agent: "shikamaru"` ou `"kakashi"`).
- Entrega final aguardando revisão humana quando não tiver sido disparada por alteração Git (`state: "review"`, `agent: "sasuke"`).

Nunca chame `office_update` antes ou depois de pequenas leituras ou edições individuais de arquivo.
