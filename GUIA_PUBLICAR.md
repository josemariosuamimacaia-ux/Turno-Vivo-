# Turno Vivo - como publicar

1. GitHub: novo repositório, enviar TODOS estes ficheiros soltos na raiz (sem pastas, sem ZIP).
2. Render: New > Blueprint > escolher o repositório. Cria a app e a base de dados `turnovivo-db`.
   (Se criares à mão: Start Command = `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
   e variáveis SECRET_KEY, DATABASE_URL, COOKIE_SECURE=1, TZ_HORAS=1.)
3. Variáveis opcionais: WHATSAPP (ex. 244900000000), CONTACTO (email), LIMITE_GRATIS (padrão 5), TOLERANCIA_MIN (padrão 10).
4. Abrir /saude: deve mostrar {"app":"ok","db":"ok","motor":"postgres"}. Se motor for "sqlite", falta a DATABASE_URL (os dados perdem-se a cada deploy).
5. Google: no Search Console escolhe "Prefixo do URL" com o endereço do site (ex. https://turnovivo.onrender.com).
   Método ficheiro HTML: põe o nome do ficheiro (ex. google1234abcd.html) na variável GOOGLE_FICHEIRO.
   Método etiqueta HTML: põe só o valor de content="..." na variável GOOGLE_META. Depois clica Verificar.
   Por fim: Search Console > adicionar o site > verificar (ficheiro HTML na raiz ou meta tag) > enviar /sitemap.xml.
