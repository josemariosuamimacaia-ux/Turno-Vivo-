# Turno Vivo - publicar

1. GitHub: enviar TODOS os ficheiros soltos na raiz (sem pastas, sem ZIP).
2. Armazenamento (Neon, grátis): neon.tech > criar projeto > copiar a "connection string"
   (começa por postgresql://...). No Render > Environment: variável DATABASE_URL = essa ligação.
   Para trocar de armazenamento no futuro, basta mudar o valor de DATABASE_URL. As tabelas criam-se sozinhas.
3. Render: Start Command = gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 ; Root Directory vazio.

## Variáveis
Obrigatórias: DATABASE_URL, SECRET_KEY, COOKIE_SECURE=1, PYTHON_VERSION=3.12.6
Dono: DONO_EMAIL = o email da tua conta de gestor (dá acesso a /dono para ativar pagamentos)
Pagamento: o cliente toca "Já paguei" e o pacote é liberado na hora; em /dono confirmas ("Confirmar pago") ou bloqueias ("Não pago, bloquear").
Dados que o cliente vê: PAG_TITULAR: PAG_TITULAR, PAG_BANCO, PAG_IBAN, PAG_EXPRESS (usa só as que tiveres), WHATSAPP (ex. 244900000000)
Opcionais: TZ_HORAS=1, CONTACTO (email), GOOGLE_FICHEIRO ou GOOGLE_META

## Pacotes (limites automáticos, definidos no app.py em PLANOS)
Mínimo 5 000 Kz: até 30 func., relatórios 3 meses, sem CSV, sem alertas
Max 10 000 Kz: até 60 func., 12 meses, CSV, alertas
Pro 20 000 Kz: até 160 func., histórico completo, CSV, alertas
Empresarial (mais de 160): em /dono > Pacote Empresarial indicas o código do negócio, o nº de funcionários e a duração.
Teste grátis 14 dias (limites do Mínimo). 3 meses = 10% de desconto. Cada pacote = 1 estabelecimento.

Sem plano grátis permanente. Contas que nunca pagaram e expiraram há mais de 90 dias são apagadas sozinhas (1 vez por dia), para poupar armazenamento.
