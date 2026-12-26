# Apache 2.4.71 (Alpine 3.24), pinned by digest.
FROM httpd:2.4-alpine@sha256:32bd0639bcc4917ef1fd9363a1d9dd2dd9c498565118b062a10d51e43a5c3a24
# mod_dav_fs keeps its lock database in a DBM file: Alpine ships the driver separately.
# libqrencode-tools: qrencode, for infra/compose/pair.sh.
RUN apk add --no-cache apr-util-dbm_gdbm libqrencode-tools
COPY httpd.conf /usr/local/apache2/conf/httpd.conf
