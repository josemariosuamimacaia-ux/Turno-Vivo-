# Turno Vivo - publicar

1. GitHub: enviar TODOS os ficheiros soltos na raiz (sem pastas, sem ZIP). Substitui os que já existem.
2. Armazenamento (Neon, grátis): neon.tech > criar projeto > copiar a "connection string" (começa por postgresql://...).
   No Render > Environment: variável DATABASE_URL = essa ligação. As tabelas criam-se sozinhas.
3. Render: Start Command = gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 ; Root Directory vazio.
4. Abre /saude: deve mostrar "db": "ok". Abre /ping: deve mostrar "ok".

## Variáveis
Obrigatórias: DATABASE_URL, SECRET_KEY, COOKIE_SECURE=1, PYTHON_VERSION=3.12.6
Dono: DONO_EMAIL = o email da tua conta de gestor. Cria PRIMEIRO a tua conta com esse email (quem registar esse email primeiro fica com acesso a /dono).
Pagamento: o cliente toca "Já paguei" e o pacote é liberado na hora; em /dono confirmas ("Confirmar pago") ou bloqueias ("Não pago, bloquear").
Dados que o cliente vê: PAG_TITULAR, PAG_BANCO, PAG_IBAN, PAG_EXPRESS (usa só as que tiveres), WHATSAPP (ex. 244900000000)
Opcionais: TZ_HORAS=1, TOLERANCIA_MIN=10, CONTACTO (email), GOOGLE_FICHEIRO ou GOOGLE_META

## Google (para o site ser encontrado)
- No Search Console, depois de publicar, abre "Inspeção de URL" > testar URL publicado. O robots.txt e o sitemap já não dependem da base de dados.
- O Render grátis adormece depois de 15 min sem visitas e demora a acordar; o Google pode falhar nesse momento e mostrar "bloqueado pelo robots.txt".
  Solução grátis: criar uma conta em uptimerobot.com > Add monitor > HTTP(s) > URL https://TEU-SITE.onrender.com/ping > intervalo 5 minutos.
  Usa /ping (não usa a base de dados, por isso não gasta as horas grátis do Neon).
- Se o Google ainda mostrar o erro antigo, espera até 24 horas (ele guarda o robots.txt) e testa de novo.

## Pacotes (limites automáticos, definidos no app.py em PLANOS)
Mínimo 5 000 Kz: até 30 func., relatórios 3 meses, sem CSV, sem alertas
Max 10 000 Kz: até 60 func., 12 meses, CSV, alertas
Pro 20 000 Kz: até 160 func., histórico completo, CSV, alertas
Empresarial (mais de 160): em /dono > Pacote Empresarial indicas o código do negócio, o nº de funcionários e a duração.
Teste grátis 14 dias (limites do Mínimo). 3 meses = 10% de desconto. Cada pacote = 1 estabelecimento.
Cada negócio só pode ter 1 pagamento liberado e ainda por confirmar (MAX_POR_VERIFICAR no app.py). O seguinte fica a aguardar a tua confirmação.

Sem plano grátis permanente. Contas que nunca pagaram e expiraram há mais de 90 dias são apagadas sozinhas (1 vez por dia).

## Novidades desta versão
- Design novo (painel ao vivo, escala em grelha, ponto em ecrã grande).
- Gestor pode mudar o PIN de cada funcionário e a sua própria palavra-passe (página Conta).
- Gestor esqueceu a palavra-passe: em /dono > "Gestor esqueceu a palavra-passe" geras uma temporária e envias-lha.
- Turnos com nota (ex. caixa, cozinha). Reativar funcionário não permite PIN repetido.
- A ligação à base de dados é reutilizada em cada pedido (páginas bem mais rápidas) e tem tempo limite curto.
