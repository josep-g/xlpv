# XLPV · Préstecs de biblioteca

Xicotet programa per a qui té carnet de la **Xarxa de Lectura Pública Valenciana**
([xlpv.gva.es](https://xlpv.gva.es)). Per a un o més carnets:

- consulta tots els préstecs i quan vencen;
- **renova automàticament** els que vencen en 2 dies o menys, si la biblioteca ho permet (vegeu [Renovació automàtica](#renovació-automàtica));
- avisa si algun carnet està suspés;
- genera un informe, `xlpv_report.html`, que s'obri amb qualsevol navegador.

Colors de l'informe: **verd** renovat ara · **groc** renovable · **gris** no renovable ·
**roig** venç en 2 dies o menys.

## Renovació automàtica

Cada vegada que s'executa, el programa:

1. Mira tots els préstecs de cada carnet.
2. Si un **venç en 2 dies o menys** i la web de la XLPV mostra el botó *Renovar*, el prem automàticament.
3. Torna a carregar la llista i comprova que la data de venciment ha canviat. A l'informe,
   els préstecs renovats ixen en **verd**.

Limitacions:

- **Només renova quan s'executa.** Si l'obris a mà de tant en tant, se't pot passar la finestra
  dels 2 dies. Per això és recomanable que s'execute sol cada dia (vegeu més avall).
- **Si la biblioteca no permet renovar** (s'ha arribat al màxim de renovacions, algú ha reservat
  el llibre o el carnet està suspés), no ho pot fer. A l'informe ix en **gris** o en **roig**
  perquè ho veges i el tornes a temps.

## Què cal

Només **Python 3.9 o superior**. No cal instal·lar cap paquet.

- **Mac:** obri el Terminal i escriu `python3 --version`. Si no el tens, el Mac t'oferirà instal·lar-lo.
- **Windows:** instal·la Python des de [python.org](https://www.python.org/downloads/)
  i marca l'opció *Add Python to PATH*.

## Posada en marxa

1. Descarrega el projecte: botó verd **Code → Download ZIP** a GitHub, i descomprimeix-lo.
2. Fes una còpia de `config.ini.example` i anomena-la `config.ini`.
3. Obri `config.ini` amb un editor de text i posa-hi els carnets. **Cada línia és un carnet
   diferent**: a l'esquerra, el número de carnet; a la dreta del `=`, la seua contrasenya.
   Pots posar-ne tants com vulgues, per exemple un per a cada membre de la família:
   ```ini
   [xlpv_users]
   100000000 = contrasenya_del_primer_carnet
   100000001 = contrasenya_del_segon_carnet
   100000002 = contrasenya_del_tercer_carnet
   ```
   El programa els revisa tots i l'informe mostra els préstecs de cada carnet per separat.
4. Obri el Terminal (o el *Símbol del sistema* a Windows) dins de la carpeta i executa:
   ```bash
   python3 xlpv.py
   ```
   A Windows pot ser `python xlpv.py`.
5. Obri `xlpv_report.html` amb el navegador.

## Opcions

| Ordre | Què fa |
|---|---|
| `python3 xlpv.py --html informe.html` | Guarda l'informe amb un altre nom |
| `python3 xlpv.py --config altre.ini` | Usa un altre fitxer de carnets |
| `python3 xlpv.py --debug` | Guarda les pàgines a `debug_dumps/` per a revisar errors |

## Que s'execute sol cada dia (opcional)

Així no et caldrà recordar-te'n: renovarà a temps i l'informe estarà sempre al dia.

- **Mac:** `crontab -e` i afig una línia com aquesta (cada dia a les 8:00):
  ```
  0 8 * * * cd /ruta/a/la/carpeta/xlpv && /usr/bin/python3 xlpv.py >> xlpv.log 2>&1
  ```
- **Windows:** *Programador de tasques → Crea una tasca bàsica → Diàriament*, amb el programa
  `python` i l'argument `xlpv.py`, i com a carpeta d'inici la del projecte.

## Privacitat

- Les contrasenyes només estan a `config.ini`, al teu ordinador. Aquest fitxer **no es puja mai**
  a GitHub (està al `.gitignore`).
- El programa només es connecta a `xlpv.gva.es`.
- L'informe i les pàgines de depuració contenen dades personals (noms i títols). No els compartisques.

## Avís

No és un programa oficial de la Generalitat. Si la web de la XLPV canvia, pot deixar de funcionar
fins que s'adapte.
