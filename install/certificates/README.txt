Certificates that this installation has to trust, as .pem files: the public certificate of your
organisation's own authority, when it signed that of the model server or of a database. No private keys.

  settings.env      LLM_CA_FILE=/certificates/<file>.pem
  connections.env   ...?sslmode=verify-full&sslrootcert=/certificates/<file>.pem
