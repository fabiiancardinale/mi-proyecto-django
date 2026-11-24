-- Django crea una base "test_ematel" al correr los tests.
GRANT ALL PRIVILEGES ON `test\_%`.* TO 'ematel'@'%';
FLUSH PRIVILEGES;
