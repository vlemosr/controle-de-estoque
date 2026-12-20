# Sistema de Cadastro e Estoque de Cachaças

Sistema web leve e offline para cadastrar cachaças e controlar a quantidade em estoque, salvando tudo em um banco de dados **SQLite** (`cachacas.db`).

## Como usar

### Opção 1 — Duplo clique (mais prática no Windows)
Dê um duplo clique em **`iniciar.bat`**. O navegador abrirá automaticamente em `http://127.0.0.1:8000`.

### Opção 2 — Terminal
```powershell
python app.py
```

Para encerrar o servidor, feche a janela do terminal ou pressione `Ctrl + C`.

## O que o sistema faz
- **Cadastrar cachaça**: informe o nome, quantidade inicial e uma observação opcional (ex.: madeira, cidade, safra).
- **Ajustar quantidade na lista**: use os botões `−` e `+` ou digite o número diretamente no campo da quantidade.
- **Buscar, filtrar e ordenar**: pesquise por nome/observação, filtre por *Todas*, *Em estoque* ou *Zeradas* e ordene por nome, quantidade ou atualização.
- **Editar e excluir**: altere nome/observação ou remova rótulos com confirmação.
- **Exportar CSV**: baixe sua lista completa para abrir no Excel ou Google Sheets.
- **Sem dependências externas**: usa apenas a biblioteca padrão do Python + SQLite.

## Backup dos dados
Todos os registros ficam salvos no arquivo **`cachacas.db`** dentro desta pasta. Para fazer backup, basta copiar esse arquivo.
